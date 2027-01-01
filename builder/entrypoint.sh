#!/bin/bash
set -euo pipefail

export EMAIL="AllStarLink <autobuild@allstarlink.org>"
workdir=$(mktemp -d)
mkdir "$workdir/Allmon3"
tar -C /source --exclude=./.git -cf - . | tar -C "$workdir/Allmon3" -xf -
cd "$workdir/Allmon3"
make docker-deb DPKG_BUILTOPTS='-b --no-sign'
cp "$workdir"/*.deb /packages/
