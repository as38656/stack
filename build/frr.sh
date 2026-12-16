#!/bin/bash

# shellcheck source=build/lib.sh
source "$(dirname "$0")/lib.sh"
# shellcheck source=/dev/null
source /stack/frr.env

: "${FRR_VERSION:?}" "${FRR_COMPONENT:?}" "${FRR_KEY_FINGERPRINT:?}"

FRR_URL=https://deb.frrouting.org/frr
FRR_PACKAGES=(frr frr-pythontools)
suite=$(. /etc/os-release && echo "$VERSION_CODENAME")

apt-get update
apt-get install -y --no-install-recommends gpg gpgv

mkdir -p /work/frr/debs
cd /work/frr

gpg --dearmor </stack/keys/frr.asc >frr.gpg
curl -fsSL --retry 3 -o InRelease "$FRR_URL/dists/$suite/InRelease"
gpgv --keyring ./frr.gpg --status-fd 3 --output Release InRelease 3>status
if ! awk -v fpr="$FRR_KEY_FINGERPRINT" '$2 == "VALIDSIG" && $NF == fpr { found = 1 } END { exit !found }' status; then
	echo "InRelease is not signed by $FRR_KEY_FINGERPRINT" >&2
	cat status >&2
	exit 1
fi

PYTHONPATH=/stack python3 -m aptrepo fetch \
	--release Release \
	--base-url "$FRR_URL" \
	--suite "$suite" \
	--component "$FRR_COMPONENT" \
	--architecture amd64 \
	--version "$FRR_VERSION" \
	--dest debs \
	"${FRR_PACKAGES[@]}"

for package in "${FRR_PACKAGES[@]}"; do
	deb=$(echo debs/"${package}"_*.deb)
	if [[ $(dpkg-deb --field "$deb" Package) != "$package" || $(dpkg-deb --field "$deb" Version) != "$FRR_VERSION" ]]; then
		echo "$deb is not $package $FRR_VERSION" >&2
		exit 1
	fi
done

publish frr debs/*.deb
