#!/bin/bash
#
# Publish built packages to a GitHub release and the AllStarLink apt
# repository. Run by the Make and Publish Pkgs workflow.
#
#   builder/publish.sh -r devel|beta --gh-rel TAG -o "RELEASE..." DEBS_DIR
#   builder/publish.sh -r devel|beta --gh-rel TAG -o "RELEASE..." --check
#
# DEBS_DIR has a directory debs-<release>-<arch> of .deb files for each
# build. --check only tests that the GitHub release and the apt repositories
# can be reached.
#
# Running it again after a failure is safe: files already published are
# skipped if they are the same, and are an error if they are different.
#
# Needs GH_TOKEN, GH_REPO (owner/name), APTLY_API_USER, APTLY_API_PASS and
# APTLY_GPG_PASSPHRASE in the environment.

set -euo pipefail
shopt -s nullglob

API=${APTLY_API_URL:-https://repo-admin.allstarlink.org/api}

fail() {
  echo "publish.sh: $*" >&2
  exit 1
}

STREAM='' GH_REL='' OPERATING_SYSTEMS='' DEBS_DIR='' CHECK=''
while [[ $# -gt 0 ]]; do
  case $1 in
    -r) STREAM="$2"; shift 2 ;;
    --gh-rel) GH_REL="$2"; shift 2 ;;
    -o) OPERATING_SYSTEMS="$2"; shift 2 ;;
    --check) CHECK=yes; shift ;;
    -*) fail "unknown option $1" ;;
    *) DEBS_DIR="$1"; shift ;;
  esac
done

[ -n "$STREAM" ] || fail "missing -r"
[ -n "$GH_REL" ] || fail "missing GitHub release tag"
[ -n "$OPERATING_SYSTEMS" ] || fail "missing -o"
for v in GH_TOKEN GH_REPO APTLY_API_USER APTLY_API_PASS APTLY_GPG_PASSPHRASE; do
  [ -n "${!v:-}" ] || fail "$v is not set"
done
for c in curl gh jq; do
  command -v "$c" > /dev/null || fail "$c is not installed"
done
read -ra OSES <<< "$OPERATING_SYSTEMS"

# curl reads the login from a file descriptor so it is not in the process list
aptly() {
  local login="$APTLY_API_USER:$APTLY_API_PASS"
  login=${login//\\/\\\\}
  curl --silent --show-error --fail-with-body \
    -K <(printf 'user = "%s"\n' "${login//\"/\\\"}") "$@"
}

# If this stops early, remove what it uploaded but did not import
dir=''
cleanup() {
  [ -z "$dir" ] || aptly -X DELETE "$API/files/$dir" > /dev/null || true
}
trap cleanup EXIT

# name and sha256 of each file already in the GitHub release
ASSETS=$(gh release view "$GH_REL" --json assets --jq '.assets[] | "\(.name) \(.digest)"') ||
  fail "cannot read GitHub release $GH_REL in $GH_REPO; create it first"
for os in "${OSES[@]}"; do
  aptly "$API/repos/asl3-$os-$STREAM" > /dev/null ||
    fail "cannot read apt repository asl3-$os-$STREAM"
done
if [ -n "$CHECK" ]; then
  echo "Release $GH_REL and the $STREAM repositories for ${OSES[*]} are ready"
  exit 0
fi

# Check everything before changing anything
upload=()
declare -A seen
for os in "${OSES[@]}"; do
  debs=("$DEBS_DIR/debs-$os-"*/*.deb)
  [ ${#debs[@]} -gt 0 ] || fail "no packages for $os in $DEBS_DIR"
  for deb in "${debs[@]}"; do
    name=$(basename "$deb")
    [ -z "${seen[$name]:-}" ] || fail "$name was made by two builds"
    seen[$name]=1
    sum=$(sha256sum "$deb" | cut -d' ' -f1)
    old=$(awk -v n="$name" '$1 == n {print $2}' <<< "$ASSETS")
    if [ -z "$old" ]; then
      upload+=("$deb")
    elif [ "$old" = "sha256:$sum" ]; then
      echo "$name is already in release $GH_REL"
    else
      fail "a different $name is already in release $GH_REL; raise the package version"
    fi
  done
done

if [ ${#upload[@]} -gt 0 ]; then
  echo "Uploading ${#upload[@]} packages to GitHub release $GH_REL"
  gh release upload "$GH_REL" "${upload[@]}"
fi

for os in "${OSES[@]}"; do
  # Each run has its own upload directory, so runs cannot mix their files
  dir="${GH_REPO##*/}-$os-${GITHUB_RUN_ID:-$$}-${GITHUB_RUN_ATTEMPT:-1}"
  for deb in "$DEBS_DIR/debs-$os-"*/*.deb; do
    echo "Uploading $(basename "$deb") to the apt server"
    aptly --retry 3 -X POST -F "file=@\"$deb\"" "$API/files/$dir" > /dev/null
  done
  echo "Adding packages to asl3-$os-$STREAM"
  result=$(aptly -X POST "$API/repos/asl3-$os-$STREAM/file/$dir")
  jq -r '.Report | (.Added // [])[], (.Warnings // [])[]' <<< "$result"
  # aptly reports files it refused in the answer, not as an HTTP error
  if ! jq -e '(.FailedFiles // []) | length == 0' <<< "$result" > /dev/null; then
    fail "the apt server refused some packages for $os"
  fi
  dir=''  # aptly removes it after importing everything
done

for os in "${OSES[@]}"; do
  echo "Publishing $os"
  jq -n '{Signing: {Batch: true, Passphrase: env.APTLY_GPG_PASSPHRASE}}' |
    aptly -X PUT -H 'Content-Type: application/json' --data @- "$API/publish/:./$os" > /dev/null
done
echo "Published to $STREAM for ${OSES[*]}"
