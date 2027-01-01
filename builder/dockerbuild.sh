#!/bin/bash
set -euo pipefail

source_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
release=bookworm
output_dir="$(dirname "$source_dir")/_debs"
engine=${DOCKER:-docker}

while [[ $# -gt 0 ]]; do
  case $1 in
    -a|--architecture)
      if [[ ${2:-} != amd64 ]]; then
        echo "The package build supports amd64 only" >&2
        exit 1
      fi
      ;;
    -o|--operating-system|--operating-systems)
      release=${2:?Debian release required}
      ;;
    -d|--output-dir)
      output_dir=${2:?Output directory required}
      ;;
    *)
      echo "Unknown option $1" >&2
      exit 1
      ;;
  esac
  shift 2
done

case $release in
  bookworm|trixie) ;;
  *) echo "Unsupported Debian release: $release" >&2; exit 1 ;;
esac

mkdir -p "$output_dir"
output_dir=$(cd "$output_dir" && pwd)
image="allmon3-builder.$release.amd64"
"$engine" build --platform linux/amd64 -f "$source_dir/builder/Dockerfile" -t "$image" \
  --build-arg ARCH=amd64 --build-arg OS="$release" \
  "$source_dir/builder"
"$engine" run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" \
  -v "$source_dir:/source:ro" -v "$output_dir:/packages" "$image"
