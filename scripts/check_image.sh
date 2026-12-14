#!/bin/sh
# Fail if an image we're about to push contains a secret-looking file.
# Secrets reach the containers only at run time, from the server's .env;
# .dockerignore keeps them out of the build, and this double-checks the result.
# Usage: scripts/check_image.sh <image> <dir in the image to search>
set -eu
image="$1"
dir="$2"
found=$(docker run --rm --entrypoint sh "$image" -c \
  "find '$dir' \( -name '.env' -o -name '.env.*' -o -name '*.pem' -o -name '*.key' \) ! -name '.env.example' 2>/dev/null || true")
if [ -n "$found" ]; then
  echo "NOT SAFE TO PUSH: $image contains:"
  echo "$found"
  exit 1
fi
echo "$image: no .env or key files in $dir"
