FROM maven:3.9-eclipse-temurin-21@sha256:99e61abcff91a9b1333463bd8451fb18495d6eba9250ac66a338b518f8278320 AS build
WORKDIR /src
COPY pom.xml .
COPY build-jar.sh .
COPY src src
RUN --mount=type=cache,id=spe-orders-maven-v1,target=/root/.m2,sharing=locked sh build-jar.sh

FROM eclipse-temurin:21-jre@sha256:6685f53f44eb3e4878625c6995e05384066e9d400df2eb18fcc7888740492ec7
WORKDIR /app
COPY --from=build /src/target/orders.jar .
USER 10001
ENTRYPOINT ["java", "-XX:ActiveProcessorCount=2", "-XX:TieredStopAtLevel=1", "-jar", "orders.jar"]
