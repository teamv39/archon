FROM gradle:8.12-jdk21 AS build
WORKDIR /work
COPY archon-core-service/ .
RUN gradle --no-daemon test installDist
FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build /work/build/install/archon-core-service/ .
COPY docs/architecture/contracts/extraction-v1.json .
USER 10001
CMD ["bin/archon-core-service"]
