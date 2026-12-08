# Both stages use the fixture's digest-pinned Maven distribution.
ARG MAVEN_IMAGE=scratch
FROM ${MAVEN_IMAGE} AS resolve
WORKDIR /src
COPY pom.xml build-jar.sh ./
COPY src src
# The fixture uses released JARs and POMs. Normalize their names and metadata
# so identical bytes from Central and its mirror have one reviewable digest.
RUN --mount=type=secret,id=maven_settings,target=/root/.m2/settings.xml \
    --mount=type=secret,id=java_trust,target=/run/secrets/java-trust \
    if [ -f /run/secrets/java-trust ]; then export MAVEN_OPTS=-Djavax.net.ssl.trustStore=/run/secrets/java-trust; fi && \
    MAVEN_ARGS=--strict-checksums SPE_CI_CENTRAL_MIRROR=1 sh build-jar.sh && \
    cd /root/.m2 && find repository -type f \( -name '*.jar' -o -name '*.pom' \) -print0 > /tmp/files && \
    LC_ALL=C sort -z /tmp/files -o /tmp/files && \
    tar --format=gnu --mtime=@0 --numeric-owner --owner=0 --group=0 --mode=0644 \
        --use-compress-program='gzip -n' -cf /repository.tar.gz --null -T /tmp/files
# Recompile from source with an empty target and networking disabled. An
# incomplete snapshot fails here, before it can be saved or distributed.
FROM ${MAVEN_IMAGE} AS verify
WORKDIR /src
COPY --from=resolve /repository.tar.gz /
COPY pom.xml ./
COPY src src
RUN --network=none mkdir -p /root/.m2 && tar -C /root/.m2 -xzf /repository.tar.gz && \
    mvn -o -B -ntp -DskipTests package && test -s target/orders.jar
FROM scratch AS export
COPY --from=verify /repository.tar.gz /

# A separate target seeds the runner's fixture-specific BuildKit mount. The
# standard fixture Dockerfile and the regression's changed SQL both compile in it.
FROM ${MAVEN_IMAGE} AS seed
RUN --mount=type=bind,source=repository.tar.gz,target=/tmp/repo.tgz \
    --mount=type=cache,id=spe-orders-maven-v1,target=/root/.m2,sharing=locked \
    tar -C /root/.m2 -xzf /tmp/repo.tgz && \
    printf '%s\n' '<settings><offline>true</offline></settings>' > /root/.m2/settings.xml
