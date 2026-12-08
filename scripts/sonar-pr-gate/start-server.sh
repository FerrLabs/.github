#!/usr/bin/env bash
set -euo pipefail

version=$1
workdir=$2

[[ $version =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "::error::unexpected SonarQube version '$version'"; exit 1; }

mkdir -p "$workdir"
if [ ! -d "$workdir/sonarqube-$version" ]; then
  curl -fsSL --retry 3 -o "$workdir/sonarqube.zip" \
    "https://binaries.sonarsource.com/Distribution/sonarqube/sonarqube-$version.zip"
  unzip -q "$workdir/sonarqube.zip" -d "$workdir"
  rm "$workdir/sonarqube.zip"
fi

home="$workdir/sonarqube-$version"
cat >> "$home/conf/sonar.properties" <<PROPERTIES
sonar.web.host=127.0.0.1
sonar.web.port=${SONAR_PORT:-9000}
sonar.web.javaOpts=-Xmx512m -Xms128m
sonar.ce.javaOpts=-Xmx1g -Xms128m
sonar.search.javaOpts=-Xmx512m -Xms512m -XX:MaxDirectMemorySize=256m
sonar.search.javaAdditionalOpts=-Dnode.store.allow_mmap=false
sonar.telemetry.enable=false
sonar.updatecenter.activate=false
PROPERTIES

nohup java -jar "$home"/lib/sonar-application-*.jar > "$workdir/sonarqube.log" 2>&1 &
