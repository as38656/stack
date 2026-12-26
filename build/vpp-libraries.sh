#!/bin/bash
# Print the libraries that VPP builds from source and links into its packages.
# dpkg does not know them, so portage reads this list from the release.
#
#   build/vpp-libraries.sh VPP_SOURCE VPP_VERSION
set -euo pipefail

source=${1:?usage: $0 VPP_SOURCE VPP_VERSION}
version=${2:?usage: $0 VPP_SOURCE VPP_VERSION}
external=$source/build/external

# The install target names the libraries for this architecture. make -q ends
# with 1 when a target is not up to date.
database=$(make -C "$external" -pnq install 2>/dev/null || (($? == 1)))
names=$(sed -n 's/^install: //p' <<<"$database" | tr ' ' '\n' | sed -n 's/-install$//p' | sort)
if [[ -z $names ]]; then
	echo "$external names no libraries" >&2
	exit 1
fi

library_version() {
	# shellcheck disable=SC2016
	make -s -C "$external" --no-print-directory \
		--eval 'stack-version: ; @echo $(or $($(LIBRARY)_version_str),$($(LIBRARY)_version))' \
		LIBRARY="$1" stack-version
}

entries=()
for name in $names; do
	library=$(library_version "$name")
	if [[ ! $library =~ ^[0-9][A-Za-z0-9.+-]*$ ]]; then
		echo "$name has no version: \"$library\"" >&2
		exit 1
	fi
	entries+=("$(printf '    { "name": "%s", "version": "%s" }' "$name" "$library")")
done

printf '{\n  "vpp": "%s",\n  "libraries": [\n' "$version"
(
	IFS=$'\n'
	sed '$!s/$/,/' <<<"${entries[*]}"
)
printf '  ]\n}\n'
