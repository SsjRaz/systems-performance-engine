"""Docker Compose lifecycle for a trusted application and a disposable PostgreSQL database."""

from contextlib import contextmanager, ExitStack
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import tempfile
import time


def checked_path(checkout, path, *, directory=False):
    resolved = (checkout / path).resolve()
    if not resolved.is_relative_to(checkout) or not (
        resolved.is_dir() if directory else resolved.is_file()
    ):
        raise ValueError("Compose build inputs, SQL and configuration must exist inside the checkout")
    return resolved


def disposable_model(model, project, checkout, settings):
    """Validate the resolved model before giving any build or lifecycle command to Docker."""
    app, db = settings["app"], settings["database"]
    if set(model) - {"name", "services", "networks", "volumes"} or set(model["services"]) != {app, db}:
        raise ValueError("expected a two-service Compose application with private networks and volumes")
    model.pop("name", None)
    for kind, driver in (("volumes", "local"), ("networks", "bridge")):
        for key, resource in model.get(kind, {}).items():
            if (
                resource.get("name") != f"{project}_{key}"
                or resource.get("driver", driver) != driver
                or set(resource) - {"name", "driver", "internal", "ipam"}
                or resource.get("ipam")
            ):
                raise ValueError(f"only project-owned local Compose {kind} are supported")
            del resource["name"]  # Compose derives a new physical name under each run's -p.
    allowed = {
        "image",
        "build",
        "command",
        "entrypoint",
        "environment",
        "working_dir",
        "user",
        "init",
        "depends_on",
        "healthcheck",
        "ports",
        "expose",
        "networks",
        "volumes",
        "restart",
        "platform",
        "mem_limit",
        "cpus",
        "read_only",
        "stop_signal",
        "stop_grace_period",
    }
    for name, service in model["services"].items():
        if set(service) - allowed:
            raise ValueError(f"unsupported Compose service options on {name}")
        service.pop("ports", None)  # Only SPE publishes a port, on loopback.
        service["restart"] = "no"
        for mount in service.get("volumes", []):
            if mount.get("type") != "volume" or mount.get("source") not in model.get("volumes", {}):
                raise ValueError("service mounts must use project-owned named volumes")
        if any(
            options and set(options) - {"aliases"} for options in service.get("networks", {}).values()
        ):
            raise ValueError("only project networks with optional aliases are supported")
    database = model["services"][db]
    check = database.get("healthcheck") or {}
    if not check.get("test") or check.get("disable") or check["test"][0] == "NONE":
        raise ValueError("PostgreSQL needs an enabled Compose healthcheck")
    if not database.get("image") or "build" in database or not database.get("volumes"):
        raise ValueError("PostgreSQL requires a registry image and a project-owned data volume")
    if database.get("depends_on"):
        raise ValueError("the database must start independently of the application")
    build = model["services"][app].get("build")
    if not isinstance(build, dict) or set(build) - {"context", "dockerfile", "args", "target"}:
        raise ValueError("the application needs a local Compose build context and Dockerfile")
    context = checked_path(checkout, build["context"], directory=True)
    checked_path(checkout, context / build.get("dockerfile", "Dockerfile"))
    return model


def content_id(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class ComposeStudy(ExitStack):
    def __init__(self, cfg, work, output, run, write_json):
        super().__init__()
        self.settings = cfg["compose"]
        self.build_timeout = cfg["build_timeout_s"]
        self.ready_timeout = max(1, math.ceil(cfg["readiness"]["timeout_ms"] / 1000))
        self.work, self.output = work, output
        self.run, self.write_json = run, write_json
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "GIT_"))}
        self.env["COMPOSE_DISABLE_ENV_FILE"] = "1"  # Each source model explicitly selects its own .env.
        self.prefix = "spe-" + secrets.token_hex(12)
        self.ledger = {
            "schema_version": 1,
            "backend": "compose-postgresql",
            "revisions": {},
            "instances": [],
        }
        self.inputs = {}
        self.models = {}

    def save(self):
        self.write_json(self.output / "environment.json", self.ledger)

    def command(
        self, args, log, *, operation=None, capture=False, timeout=60, cleanup=False, stdin=None
    ):
        with tempfile.TemporaryFile() as result:
            code = self.run(
                ["docker", *args],
                self.work,
                timeout,
                env=self.env,
                cleanup=cleanup,
                stdout=result if capture else log,
                stderr=log,
                stdin=stdin,
            )
            if code:
                label = operation or f"docker {args[0]}"
                raise ValueError(f"{label} exited with status {code} (see study log)")
            if capture:
                result.seek(0)
                data = result.read(4 * 1024 * 1024 + 1)
                if len(data) > 4 * 1024 * 1024:
                    raise ValueError("Docker command output exceeded 4 MiB")
                return data.decode().removesuffix("\n")

    def select_daemon(self, log):
        host = self.env.get("DOCKER_HOST")
        if self.env.get("DOCKER_CONTEXT") or not host:
            context = self.command(["context", "show"], log, capture=True)
            host = self.command(
                ["context", "inspect", "--format", "{{.Endpoints.docker.Host}}", context],
                log,
                capture=True,
            )
        if not host.startswith("unix://"):
            raise ValueError(
                "Compose study requires a local Unix-socket Docker daemon for loopback measurement"
            )
        self.env.pop("DOCKER_CONTEXT", None)
        self.env["DOCKER_HOST"] = host

    def remove_tag(self, tag, revision):
        with (self.output / f"build-{revision}.log").open("ab") as log:
            if self.command(["image", "ls", "-q", tag], log, capture=True, cleanup=True):
                self.command(["image", "rm", "--no-prune", tag], log, cleanup=True)
            self.ledger["revisions"][revision]["tag_cleaned"] = True
            self.save()

    def prepare(self, checkout, log, *, port):
        cfg = self.settings
        revision = checkout.name
        seed, verifier = (checked_path(checkout, cfg[k]) for k in ("seed_sql", "verify_sql"))
        scripts = {"seed_sha256": file_digest(seed), "verify_sha256": file_digest(verifier)}
        if scripts != self.ledger.setdefault("sql_inputs", scripts):
            raise ValueError("revisions have different seed or dataset verification SQL")
        self.inputs[revision] = (seed, verifier)
        if "docker_server" not in self.ledger:
            self.select_daemon(log)
            self.ledger["docker_server"] = self.command(
                ["version", "--format", "{{.Server.Version}} {{.Server.Os}}/{{.Server.Arch}}"],
                log,
                capture=True,
            )
            self.ledger["compose_version"] = self.command(
                ["compose", "version", "--short"], log, operation="docker compose version", capture=True
            )
        source = checked_path(checkout, cfg["file"])
        project = self.prefix + "-model"
        read = ["compose", "-p", project, "--project-directory", str(source.parent), "-f", str(source)]
        dotenv = source.parent / ".env"
        if dotenv.exists():
            read += ["--env-file", str(checked_path(checkout, dotenv))]
        model = disposable_model(
            json.loads(
                self.command(
                    [*read, "config", "--format", "json"],
                    log,
                    operation="docker compose config",
                    capture=True,
                )
            ),
            project,
            checkout,
            cfg,
        )
        app, db = model["services"][cfg["app"]], model["services"][cfg["database"]]
        image = db["image"]
        missing = self.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image], self.work, 30, env=self.env
        )
        if missing:
            self.command(["pull", image], log, timeout=self.build_timeout)
        info = json.loads(
            self.command(
                [
                    "image",
                    "inspect",
                    "--format",
                    '{"id":{{json .Id}},"digests":{{json .RepoDigests}}}',
                    image,
                ],
                log,
                capture=True,
            )
        )
        if not info["digests"] or self.ledger.setdefault("database_image_id", info["id"]) != info["id"]:
            raise ValueError("both revisions need the same digest-addressable PostgreSQL image")
        db["image"] = sorted(info["digests"])[0]
        # Canonicalize the temporary checkout path before hashing this revision's resolved settings.
        build = app["build"]
        context = Path(build["context"])
        build["context"] = str(context.relative_to(checkout))
        model_digest = content_id(json.dumps(model, sort_keys=True).encode())
        build["context"] = str(context)
        tag = f"{self.prefix}-{revision}:study"
        if self.command(["image", "ls", "-q", tag], log, capture=True):
            raise ValueError("study image tag already exists")
        entry = self.ledger["revisions"][revision] = dict(
            app_tag=tag,
            tag_cleaned=False,
            database_image=db["image"],
            compose_file_sha256=file_digest(source),
            resolved_model_sha256=model_digest,
        )
        self.save()
        self.callback(self.remove_tag, tag, revision)
        app["image"] = tag
        app["ports"] = [
            {
                "target": cfg["app_port"],
                "published": str(port),
                "host_ip": "127.0.0.1",
                "protocol": "tcp",
            }
        ]
        path = self.work / (revision + ".compose.json")
        self.write_json(path, model)
        self.models[revision] = path
        self.command(
            ["compose", "-p", project, "-f", str(path), "build", cfg["app"]],
            log,
            operation=f"docker compose build {cfg['app']}",
            timeout=self.build_timeout,
        )
        entry["app_image_id"] = self.command(
            ["image", "inspect", "--format", "{{.Id}}", tag], log, capture=True
        )
        self.save()

    def resources(self, project, log, *, cleanup=False):
        # A named volume with no Compose labels can still be adopted by Compose.
        # All physical names in our generated model start with the random project name.
        return any(
            self.command([*kind, "--filter", selector, "-q"], log, capture=True, cleanup=cleanup)
            for kind in (["ps", "-a"], ["volume", "ls"], ["network", "ls"])
            for selector in ("name=" + project, "label=com.docker.compose.project=" + project)
        )

    def snapshot(self, compose, project, revision, log):
        ids = self.command([*compose, "ps", "-aq"], log, capture=True).splitlines()
        if len(ids) != 2:
            raise ValueError("expected two running study containers")
        fmt = (
            '{{index .Config.Labels "com.docker.compose.service"}} {{index .Config.Labels "com.docker.compose.project"}} '
            "{{.Id}} {{.Image}} {{.State.Running}} {{.RestartCount}} {{.State.StartedAt}} "
            '{{with index .State "Health"}}{{.Status}}{{else}}none{{end}}'
            '{{range .Mounts}}{{if eq .Type "volume"}} {{.Name}}{{end}}{{end}}'
        )
        rows = self.command(["inspect", "--format", fmt, *ids], log, capture=True)
        images = {
            self.settings["app"]: self.ledger["revisions"][revision]["app_image_id"],
            self.settings["database"]: self.ledger["database_image_id"],
        }
        state = {}
        for line in rows.splitlines():
            service, owner, cid, image, running, restarts, started, health, *volumes = line.split()
            if (
                owner != project
                or images.get(service) != image
                or running != "true"
                or restarts != "0"
                or (service == self.settings["database"] and health != "healthy")
            ):
                raise ValueError("study container identity, database health or running state changed")
            state[service] = {"id": cid, "started": started, "volumes": sorted(volumes)}
        if state.keys() != images.keys():
            raise ValueError("expected the study application and database containers")
        return state

    def sql(self, compose, path, log, *, verify=False):
        cfg = self.settings
        args = [
            *compose,
            "exec",
            "-T",
            cfg["database"],
            "psql",
            "-X",
            "-w",
            "-qAt",
            "-v",
            "ON_ERROR_STOP=1",
            "--single-transaction",
            "-U",
            cfg["user"],
            "-d",
            cfg["dbname"],
        ]
        if verify:
            args += ["-c", "SET TRANSACTION READ ONLY"]
        with path.open("rb") as source:
            result = self.command(
                [*args, "-f", "-"],
                log,
                operation="PostgreSQL dataset verification" if verify else "PostgreSQL seed",
                stdin=source,
                capture=verify,
                timeout=self.build_timeout,
            )
        if verify:
            if not result.strip() or "\n" in result or len(result.encode()) > 4096:
                raise ValueError("dataset verifier must return one nonempty fingerprint row")
            return content_id(result.encode())

    def teardown(self, compose, row, log):
        project = row["project"]
        for attempt in range(3):
            try:
                self.command([*compose, "down", "--volumes", "--timeout", "2"], log, cleanup=True)
                if self.resources(project, log, cleanup=True):
                    raise ValueError(f"study resources still exist for {project}")
                row["cleaned"] = True
                self.save()
                return
            except ValueError:
                if attempt == 2:
                    raise
                time.sleep(0.25)

    @contextmanager
    def instance(self, checkout, port, name, log, ready):
        cfg = self.settings
        revision = checkout.name
        project = self.prefix + "-" + name
        compose = ["compose", "-p", project, "-f", str(self.models[revision])]
        if self.resources(project, log):
            raise ValueError("study project already exists")
        row = {"instance": name, "project": project, "revision": revision, "cleaned": False}
        self.ledger["instances"].append(row)
        self.save()
        try:
            up = [*compose, "up", "-d", "--no-build", "--pull", "never"]
            self.command(
                [*up, "--wait", "--wait-timeout", str(self.ready_timeout), cfg["database"]],
                log,
                operation="PostgreSQL startup and healthcheck",
                timeout=self.ready_timeout + 10,
            )
            seed, verifier = self.inputs[revision]
            self.sql(compose, seed, log)
            self.command([*up, "--no-deps", cfg["app"]], log, operation="Compose application startup")
            origin = f"http://127.0.0.1:{port}"
            ready(None, origin)
            row["containers"] = self.snapshot(compose, project, revision, log)
            row["dataset_sha256"] = self.sql(compose, verifier, log, verify=True)
            if self.ledger.setdefault("dataset_sha256", row["dataset_sha256"]) != row["dataset_sha256"]:
                raise ValueError("measured instances have different PostgreSQL contents")
            self.save()
            yield None, origin
            if self.sql(compose, verifier, log, verify=True) != row["dataset_sha256"]:
                raise ValueError("PostgreSQL contents changed during measurement")
            if self.snapshot(compose, project, revision, log) != row["containers"]:
                raise ValueError("a measured container was replaced during the run")
        except Exception:
            # Keep service diagnostics in the private instance log. A logging failure
            # must still reach teardown and preserve the original study error.
            try:
                self.run(
                    ["docker", *compose, "logs", "--no-color", "--tail", "60"],
                    self.work,
                    15,
                    env=self.env,
                    stdout=log,
                    cleanup=True,
                )
            except Exception as error:
                log.write(f"Could not collect service logs: {error}\n".encode())
            raise
        finally:
            self.teardown(compose, row, log)
