#!/bin/sh
# RAM per running container, the total, and the disk the images and data use.
# Usage: scripts/footprint.sh [compose project name]   (default: tenderscout)
set -eu
project="${1:-tenderscout}"
ids=$(docker ps -q --filter "label=com.docker.compose.project=$project")
if [ -z "$ids" ]; then
  echo "No running containers in compose project '$project'."
  exit 1
fi

echo "RAM now (project $project):"
# MemUsage looks like "146.1MiB / 7.8GiB"; keep the first part and add it up in MiB.
docker stats --no-stream --format '{{.Name}} {{.MemUsage}}' $ids | awk '
  function mib(v) {
    if (v ~ /GiB$/) return v * 1024
    if (v ~ /MiB$/) return v + 0
    if (v ~ /KiB$/) return v / 1024
    return v / 1048576
  }
  { m = mib($2); total += m; printf "  %-34s %8.0f MiB\n", $1, m }
  END { printf "  %-34s %8.0f MiB\n", "TOTAL", total }'

echo
echo "Images in use:"
docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Image}}' | sort -u | while read -r image; do
  docker image inspect --format '{{.Size}}' "$image" |
    awk -v i="$image" '{ printf "  %-70s %6.0f MB\n", i, $1 / 1000000 }'
done

echo
echo "Data volumes:"
docker system df -v 2>/dev/null | awk -v p="${project}_" 'index($1, p) == 1 { printf "  %-34s %s\n", $1, $NF }'
