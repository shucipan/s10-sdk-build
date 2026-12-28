#!/usr/bin/env bash
# Verify only this patch against the pinned upstream. No robot or ROS network.
set -euo pipefail
here="$(cd -- "$(dirname -- "$0")" && pwd -P)"
base='603206852b92bdc9c7214ce55c9b5b28efe434b5'
image='docker.io/library/ros@sha256:bee8749db010911a3c605b68cefbb9468163b196ea36dede752506f56272b535'
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
case "$(uname -m)" in
  arm64|aarch64) ;;
  *) echo "Use a native ARM64 host for this benchmark" >&2; exit 1 ;;
esac

echo "Base $base"
echo "ROS $image"
git init -q "$tmp/upstream"
(
  cd "$tmp/upstream"
  git remote add origin https://github.com/DeepRoboticsLab/sdk_deploy.git
  git config remote.origin.promisor true
  git config remote.origin.partialclonefilter blob:none
  git sparse-checkout set --cone src/S10_sdk_deploy src/drdds
  git fetch --quiet --no-tags --depth=1 --filter=blob:none origin "$base"
  git checkout --quiet --detach FETCH_HEAD
  test "$(git rev-parse HEAD)" = "$base"
  git apply --check --whitespace=error "$here/s10.patch"
)
mkdir "$tmp/original" "$tmp/modified"
cp -R "$tmp/upstream/src" "$tmp/original/"
git -C "$tmp/upstream" apply --whitespace=error "$here/s10.patch"
mv "$tmp/upstream/src" "$tmp/modified/"
docker pull "$image"
docker run --rm --network none --user ubuntu --cap-drop ALL \
  -e HOME=/home/ubuntu -e LANG=C.UTF-8 -e LC_ALL=C.UTF-8 \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$tmp/original:/input/original:ro" \
  -v "$tmp/modified:/input/modified:ro" \
  -v "$here/test:/test:ro" \
  --entrypoint /bin/bash "$image" -ec \
  'source /opt/ros/jazzy/setup.bash && cd /tmp && exec python3 -u /test/compare.py'
