"""Read-only discovery and preflight for a trusted Git application. No project code runs here."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import zipfile

from study_compose import checked_path, disposable_model, source_model_args


# The embedded study driver sets this to the runtime selected at build time.
GIT_EXECUTABLE = "git"
BUILDS = {"pom.xml": "maven", "build.gradle": "gradle", "build.gradle.kts": "gradle"}
COMPOSE = re.compile(r"(?:docker-)?compose(?:[.-][\w.-]+)?\.ya?ml$")
LITERAL = re.compile(r"/[A-Za-z0-9_./{}-]*$")
HEALTH = (
    "/ready",
    "/readyz",
    "/actuator/health/readiness",
    "/actuator/health",
    "/healthz",
    "/health",
)


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("expected a regular project configuration file of at most 2 MiB")
    return path.read_text(encoding="utf-8")


def yaml_document(path):
    try:
        import yaml
    except ImportError as error:
        raise ValueError(
            "reading YAML requires PyYAML for the python3 used by spe (Debian: python3-yaml)"
        ) from error
    try:
        return yaml.safe_load(read(path))
    except yaml.YAMLError as error:
        raise ValueError("unsupported or invalid YAML in " + path.name) from error


def checked_command(argv, env=None):
    try:
        result = subprocess.run(argv, capture_output=True, timeout=15, env=env, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(
            "cannot run Docker probe; check the Docker CLI, Compose plugin and daemon"
        ) from error
    if result.returncode or len(result.stdout) > 4 * 1024 * 1024:
        # Docker diagnostics or the expanded model can contain .env values.
        raise ValueError(
            "Docker probe failed ("
            + " ".join(argv[:2])
            + "); check Compose configuration and Docker access"
        )
    return result.stdout.decode().strip()


def compose_model(root, path):
    source = checked_path(root, path)
    raw = yaml_document(source)
    if not isinstance(raw, dict) or set(raw) - {
        "name",
        "version",
        "services",
        "volumes",
        "networks",
    }:
        raise ValueError("unsupported Compose source; use a self-contained two-service model")
    services = raw.get("services")
    if (
        not isinstance(services, dict)
        or len(services) != 2
        or any(
            not isinstance(s, dict) or {"extends", "env_file", "label_file"} & s.keys()
            for s in services.values()
        )
    ):
        raise ValueError(
            "expected two directly defined Compose services without external configuration files"
        )
    project = "spe-onboarding-model"
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    env["COMPOSE_DISABLE_ENV_FILE"] = "1"
    value = checked_command(["docker", *source_model_args(root, path, project)], env)
    return json.loads(value), project


def docker_health():
    host = os.environ.get("DOCKER_HOST")
    if not host or os.environ.get("DOCKER_CONTEXT"):
        context = checked_command(["docker", "context", "show"])
        host = checked_command(
            [
                "docker",
                "context",
                "inspect",
                "--format",
                "{{.Endpoints.docker.Host}}",
                context,
            ]
        )
    if not host.startswith("unix://"):
        raise ValueError("a local Unix-socket Docker daemon is required")
    socket_path = Path(host.removeprefix("unix://"))
    if not socket_path.is_absolute() or not socket_path.is_socket():
        raise ValueError("local Docker daemon socket is unavailable")
    env = dict(os.environ, DOCKER_HOST=host)
    env.pop("DOCKER_CONTEXT", None)
    # Some Docker clients return success for a formatted info request even when
    # no server answered. Pin the host and require actual server-side metadata.
    try:
        server = json.loads(
            checked_command(["docker", "--host", host, "version", "--format", "{{json .Server}}"], env)
        )
    except ValueError as error:
        raise ValueError("local Docker daemon did not return server metadata") from error
    if (
        not isinstance(server, dict)
        or not isinstance(server.get("Version"), str)
        or not server["Version"].strip()
    ):
        raise ValueError("local Docker daemon did not return a server version")
    checked_command(["docker", "compose", "version", "--short"], env)


def boot_jar(project):
    choices = []
    for pattern in ("target/*.jar", "build/libs/*.jar"):
        for path in project.glob(pattern):
            if not path.resolve().is_relative_to(project):
                continue
            try:
                with zipfile.ZipFile(path) as jar:
                    manifest = jar.read("META-INF/MANIFEST.MF")
            except (KeyError, zipfile.BadZipFile):
                continue
            if b"\nStart-Class:" in manifest and b"\nMain-Class:" in manifest:
                choices.append(path)
    if len(choices) != 1:
        raise ValueError("expected one executable Spring Boot jar in target/ or build/libs/")
    return choices[0]


def spring_directories(project):
    resources = project / "src/main/resources"
    # Spring gives external config directories precedence over packaged resources.
    paths = [resources, resources / "config", project, project / "config"]
    paths.extend(sorted((project / "config").glob("*/")))
    for path in paths:
        if path.is_dir():
            if not path.resolve().is_relative_to(project):
                raise ValueError("Spring configuration must stay inside the project")
            yield path


def check_local_spring(project):
    # Fail closed for conventional data clients, profile imports and external configuration.
    # Trusted custom application code still requires review before a study.
    paths = [project / name for name in BUILDS if (project / name).is_file()]
    for base in spring_directories(project):
        paths.extend(
            p for p in base.glob("application*") if p.suffix in (".properties", ".yaml", ".yml")
        )
    for p in paths:
        if not p.resolve().is_relative_to(project) or re.search(
            r"jdbc|r2dbc|datasource|spring-boot-starter-(data|jdbc|jooq|batch|amqp|artemis|kafka|pulsar)"
            r"|mongodb|postgresql|mysql|liquibase|flyway|spring[.-]cloud|spring\.config\.(import|location)"
            r"|(?:^|\n)\s*import\s*:|https?://(?!maven\.apache\.org|www\.w3\.org|repo\.maven\.apache\.org)",
            read(p),
            re.I,
        ):
            raise ValueError(
                "external configuration or a data dependency needs a reviewed isolated environment; use a disposable Compose setup"
            )


def tracked(root, git):
    names = git(root, "ls-files", "-z", "--cached").split("\0")
    return sorted(
        {
            p
            for name in names
            if name
            and (p := root / name).is_file()
            and not p.is_symlink()
            and p.resolve().is_relative_to(root)
        }
    )


def single(value, options, flag, description):
    options = sorted(set(options))
    if value is not None:
        return value
    if len(options) == 1:
        print(f"Inferred {description}  {options[0]}")
        return options[0]
    choices = " (choices: " + ", ".join(str(o) for o in options[:12]) + ")" if options else ""
    raise ValueError(f"provide {flag} for {description}" + choices)


def api_routes(path):
    try:
        doc = json.loads(read(path)) if path.suffix == ".json" else yaml_document(path)
    except (ValueError, UnicodeError):
        print("Incomplete API specification  " + path.name)
        return set()
    if (
        not isinstance(doc, dict)
        or not (doc.get("openapi") or doc.get("swagger"))
        or not isinstance(doc.get("paths"), dict)
    ):
        print("Incomplete API specification  " + path.name)
        return set()
    routes = set()
    for name, ops in doc["paths"].items():
        if not isinstance(name, str) or not LITERAL.fullmatch(name) or not isinstance(ops, dict):
            continue
        get = ops.get("get")
        if not isinstance(get, dict) or "requestBody" in get or get.get("security", doc.get("security")):
            continue
        params = [ops.get("parameters", []), get.get("parameters", [])]
        if any(
            not isinstance(items, list)
            or any(not isinstance(p, dict) or "$ref" in p or p.get("required") for p in items)
            for items in params
        ):
            continue
        responses = get.get("responses")
        if isinstance(responses, dict) and any(
            re.fullmatch(r"2(?:[0-9]{2}|XX)", str(k)) and isinstance(v, dict)
            for k, v in responses.items()
        ):
            routes.add(name)
    if not routes:
        print("No directly usable public GET operation in " + path.name)
    return routes


def java_routes(files):
    routes = set()
    for path in files:
        if path.suffix != ".java" or "src/main/java" not in path.as_posix():
            continue
        source = read(path)
        if "@RestController" not in source and "@Controller" not in source:
            continue
        # Only literal mappings in a single controller. Other patterns need a developer-selected GET.
        head, sep, body = source.partition("class ")
        if not sep or "class " in body:
            continue
        prefix = ""
        pattern = r'\(\s*(?:(?:path|value)\s*=\s*)?"([^"]*)"\s*\)'
        if "@RequestMapping" in head:
            match = re.search("@RequestMapping" + pattern, head)
            if not match:
                continue
            prefix = match[1]
        for getter in re.finditer("@GetMapping" + pattern, body):
            signature = body[getter.end() :].split("{", 1)[0]
            if "@RequestBody" in signature or any(
                not re.search(r"defaultValue\s*=|required\s*=\s*false", annotation)
                for annotation in re.findall(r"@Request(?:Param|Header)(?:\s*\(([^)]*)\))?", signature)
            ):
                continue
            suffix = getter[1]
            route = "/" + "/".join(s.strip("/") for s in (prefix, suffix) if s.strip("/"))
            if LITERAL.fullmatch(route):
                routes.add(route)
    return routes


def spring_settings(project):
    """Read literal, default-profile server/management settings only."""
    keys = {
        "server.port",
        "server.servlet.context-path",
        "spring.mvc.servlet.path",
        "management.endpoints.web.base-path",
        "management.server.port",
    }
    values = {}
    for base in spring_directories(project):
        for name in ("application.properties", "application.yaml", "application.yml"):
            path = base / name
            if not path.is_file():
                continue
            if path.suffix == ".properties":
                for key, value in re.findall(r"^\s*([\w.-]+)\s*[=:]\s*([^\n]*)", read(path), re.M):
                    if key in keys:
                        values[key] = value.strip()
            else:
                doc = yaml_document(path)
                for key in keys:
                    node = doc
                    for segment in key.split("."):
                        node = node.get(segment) if isinstance(node, dict) else None
                    if isinstance(node, (str, int)):
                        values[key] = str(node)
    return values


def select_project(root, files, requested):
    projects = {p.parent for p in files if p.name in BUILDS or COMPOSE.fullmatch(p.name)}
    if requested:
        base = checked_path(root, requested, directory=True)
        if base not in projects:
            raise ValueError("selected project needs a tracked build descriptor or Compose file")
        return base
    if not projects:
        raise ValueError("no tracked Maven, Gradle or Compose project found")
    if projects == {root}:
        return root
    choice = single(
        None,
        [str(d.relative_to(root)) for d in projects],
        "--project",
        "application directory",
    )
    return root / choice


def sql_choice(root, files, supplied, flag, names):
    if supplied:
        if checked_path(root, supplied) not in files:
            raise ValueError("selected SQL must be a tracked file in the project")
        return supplied
    return single(
        None,
        [str(p.relative_to(root)) for p in files if p.name.lower() in names],
        flag,
        flag[2:],
    )


def compose_settings(root, files, selected, args, spring):
    model, project = compose_model(root, selected)
    services = model["services"]
    app = single(
        args.app,
        [k for k, v in services.items() if v.get("build")],
        "--app",
        "application service",
    )
    database = single(
        args.database,
        [k for k, v in services.items() if re.search(r"(?:^|/)postgres(?:[:@]|$)", v.get("image", ""))],
        "--database",
        "PostgreSQL service",
    )
    if app not in services or database not in services:
        raise ValueError("selected service is absent from Compose")
    db_env = services[database].get("environment") or {}
    user = db_env.get("POSTGRES_USER", "postgres")
    dbname = db_env.get("POSTGRES_DB", user)
    if not all(
        isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}", value)
        for value in (user, dbname)
    ):
        raise ValueError("Compose needs public PostgreSQL user and database names")
    application = services[app]
    ports = {int(p["target"]) for p in application.get("ports", []) if p.get("protocol", "tcp") == "tcp"}
    ports.update(
        int(str(p).split("/")[0])
        for p in application.get("expose", [])
        if re.fullmatch(r"[0-9]+(?:/tcp)?", str(p))
    )
    declared = application.get("environment", {}).get("SERVER_PORT", spring.get("server.port", "8080"))
    default = {int(declared)} if str(declared).isdigit() else set()
    port = (
        args.app_port
        if args.app_port is not None
        else single(
            None,
            ports or default,
            "--app-port",
            "application container port (Spring default 8080)",
        )
    )
    cfg = dict(
        file=selected,
        app=app,
        database=database,
        app_port=port,
        user=user,
        dbname=dbname,
        verify_spring_datasource=True,
    )
    disposable_model(model, project, root, cfg)
    cfg["seed_sql"] = sql_choice(
        root, files, args.seed_sql, "--seed-sql", ("seed.sql", "data.sql", "init.sql")
    )
    cfg["verify_sql"] = sql_choice(
        root, files, args.verify_sql, "--verify-sql", ("verify.sql", "fingerprint.sql")
    )
    return cfg


def discover(args, root, git):
    files = tracked(root, git)
    project = select_project(root, files, args.project)
    files = [p for p in files if p.is_relative_to(project)]
    descriptors = [p for p in files if p.parent == project and p.name in BUILDS]
    compose = [
        str(p.relative_to(root)) for p in files if p.parent == project and COMPOSE.fullmatch(p.name)
    ]
    specs = [
        p
        for p in files
        if re.search(r"openapi|swagger", p.stem, re.I) and p.suffix in (".yaml", ".yml", ".json")
    ]
    configs = [
        p
        for p in files
        if p.stem.startswith("application") and p.suffix in (".properties", ".yml", ".yaml")
    ]
    fixtures = [p for p in files if p.suffix == ".sql"]
    for p in dict.fromkeys(
        [
            *descriptors,
            *(p for p in files if p.name in ("mvnw", "gradlew") or p.name.startswith("Dockerfile")),
            *(root / name for name in compose),
            *configs,
            *fixtures,
            *specs,
        ]
    ):
        print("Detected file  " + str(p.relative_to(root)))
    spring = spring_settings(project)
    cfg = dict(schema_version=1, workload_id="spring-get-v1")
    if compose or args.compose:
        selected = single(args.compose, compose, "--compose", "Compose file")
        cfg["compose"] = compose_settings(root, files, selected, args, spring)
    else:
        if not descriptors or not any(
            "spring-boot" in read(p) or "org.springframework.boot" in read(p) for p in descriptors
        ):
            raise ValueError("automatic local setup needs a Spring Boot Maven or Gradle project")
        check_local_spring(project)
        systems = {BUILDS[p.name] for p in descriptors}
        system = args.build_system or ("maven" if "maven" in systems else "gradle")
        if system not in systems:
            raise ValueError("selected build system is absent")
        tool, wrapper, targets = (
            ("mvn", "mvnw", ["-B", "-ntp", "-DskipTests", "package"])
            if system == "maven"
            else ("gradle", "gradlew", ["--no-daemon", "bootJar"])
        )
        if project / wrapper in files:
            tool = "./" + wrapper
        print("Inferred build  " + " ".join([tool, *targets]))
        cfg.update(
            build=[[tool, *targets]],
            start=[
                "java",
                "-jar",
                "{boot_jar}",
                "--server.address=127.0.0.1",
                "--server.port={port}",
                "--spring.docker.compose.enabled=false",
            ],
        )
        if root != project:
            cfg["working_directory"] = str(project.relative_to(root))
    prefixes = [
        spring.get(k, "").strip("/") for k in ("server.servlet.context-path", "spring.mvc.servlet.path")
    ]
    concrete_prefix = all(re.fullmatch(r"[a-zA-Z0-9_./-]*", prefix) for prefix in prefixes)
    prefix = "".join("/" + value for value in prefixes if value)
    routes = {prefix + path for path in java_routes(files)} if concrete_prefix else set()
    ready_routes = [prefix + path for path in HEALTH] if concrete_prefix else []
    if (
        concrete_prefix
        and "management.server.port" not in spring
        and any("spring-boot-starter-actuator" in read(path) for path in descriptors)
    ):
        base = spring.get("management.endpoints.web.base-path", "/actuator").strip("/")
        if re.fullmatch(r"[a-zA-Z0-9_./-]*", base):
            health = prefix + ("/" + base if base else "") + "/health"
            print("Inferred Actuator health path  " + health)
            ready_routes.append(health)
            routes.add(health)
    for spec in specs:
        routes.update(api_routes(spec))
    for route in sorted(routes):
        print("Detected GET mapping  " + route)
    complete = {r for r in routes if "{" not in r and "}" not in r}
    endpoint = single(
        args.endpoint,
        complete.difference(ready_routes),
        "--endpoint",
        "read-only GET workload",
    )
    ready = args.ready or next((r for r in ready_routes if r in complete), endpoint)
    print(
        "Inferred readiness GET" if not args.ready else "Selected readiness GET",
        ready.split("?")[0],
    )
    if not args.expect_fields and not args.expect_sha256:
        raise ValueError(
            "provide the public correctness contract with --expect-fields JSON or --expect-sha256 DIGEST"
        )
    if args.expect_fields:
        try:
            fields = json.loads(args.expect_fields)
        except ValueError as error:
            raise ValueError("--expect-fields requires a JSON object") from error
        rule = {"fields": fields}
    else:
        rule = {"sha256": args.expect_sha256}
    cfg.update(
        endpoint=endpoint,
        readiness=dict(path=ready, timeout_ms=60000),
        expected_response=rule,
    )
    return cfg


def executable(name, directory, built=False):
    if "/" in name:
        target = directory / name
        if built and not target.exists():
            print("Deferred until build  startup executable")
            return
        exists = target.is_file() and os.access(target, os.X_OK)
    else:
        exists = shutil.which(name) is not None
    if not exists:
        raise ValueError("missing or non-executable dependency: " + Path(name).name)


def doctor(root, cfg):
    executable(GIT_EXECUTABLE, root)
    if "compose" in cfg:
        settings = cfg["compose"]
        executable("docker", root)
        model, project = compose_model(root, settings["file"])
        disposable_model(model, project, root, settings)
        for key in ("seed_sql", "verify_sql"):
            if not checked_path(root, settings[key]).stat().st_size:
                raise ValueError("empty " + key)
        docker_health()
        print("Checked Compose model, local Docker service and SQL input files.")
    else:
        directory = checked_path(root, cfg.get("working_directory", "."), directory=True)
        for cmd in cfg["build"]:
            executable(cmd[0], directory)
        if "command" in cfg:
            from study_command import verify_input
            spec = cfg["command"]
            executable(spec["argv"][0].replace("{checkout}", str(directory)), directory, built=bool(cfg["build"]))
            verify_input(directory, spec)
            print("Checked command dependencies, measurement settings and frozen-input digest.")
            return
        executable(cfg["start"][0], directory, built=bool(cfg["build"]))
        if "{boot_jar}" in cfg["start"]:
            executable("javac", directory)
            check_local_spring(directory)
        print("Checked local tool dependencies and working directory.")
    print(
        "Validated the study configuration. Build products, readiness and response content are checked during study."
    )


def cli(action, argv, git, validate, load):
    parser = argparse.ArgumentParser(prog="spe " + action)
    parser.add_argument("--config", default="spe.json", type=Path, help="study JSON configuration path")
    if action == "init":
        parser.add_argument("--project", help="application directory relative to the Git root")
        parser.add_argument("--build-system", choices=["maven", "gradle"])
        for flag in (
            "compose",
            "app",
            "database",
            "seed-sql",
            "verify-sql",
            "endpoint",
            "ready",
        ):
            parser.add_argument("--" + flag)
        parser.add_argument("--app-port", type=int)
        expected = parser.add_mutually_exclusive_group()
        expected.add_argument("--expect-fields", help="public JSON pointer to scalar map")
        expected.add_argument("--expect-sha256", help="known digest of the expected response body")
    args = parser.parse_args(argv)
    root = Path(git(None, "rev-parse", "--show-toplevel")).resolve()
    if action == "doctor":
        doctor(root, load(args.config))
        return 0
    if args.config.exists() or args.config.is_symlink():
        raise ValueError("configuration already exists; choose a new --config path")
    cfg = discover(args, root, git)
    validate(json.loads(json.dumps(cfg)))
    with os.fdopen(os.open(args.config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as stream:
        json.dump(cfg, stream, indent=2)
        stream.write("\n")
    print(
        f"Created {args.config}. Review both trusted revisions, build and start commands, GET safety and expected output before running spe study."
    )
    return 0
