#!/bin/bash
# Install the built packages on a clean Debian system and check that they work.
#
# Runs as root in a fresh debian container (see `make smoke`):
#   /out               built packages, one directory per component, read-only
#   VPP_COMMIT          commit the vpp packages must be built from
#   VPP_ETHERIP_COMMIT  commit the vpp-plugin-etherip package must be built from
#   /stack/frr.env      FRR version the frr packages must have
set -euo pipefail

: "${VPP_COMMIT:?}" "${VPP_ETHERIP_COMMIT:?}"
# shellcheck source=/dev/null
source /stack/frr.env
: "${FRR_VERSION:?}"

PLUGIN_DIR=/usr/lib/x86_64-linux-gnu/vpp_plugins
VPP_CLI=/run/vpp/cli.sock

failures=0

check() {
	local name=$1
	shift
	if "$@"; then
		echo "ok: $name"
	else
		echo "FAIL: $name"
		failures=$((failures + 1))
	fi
}

installed_version() {
	dpkg-query --showformat='${Version}' --show "$1"
}

add_local_repo() {
	export DEBIAN_FRONTEND=noninteractive

	apt-get update -qq
	apt-get install -y -qq --no-install-recommends dpkg-dev binutils >/dev/null

	mkdir -p /srv/repo
	cp /out/*/*.deb /srv/repo/
	(cd /srv/repo && dpkg-scanpackages --multiversion . >Packages 2>/dev/null)
	echo 'deb [trusted=yes] file:/srv/repo ./' >/etc/apt/sources.list.d/stack.list
	apt-get update -qq
}

install_frr_like_portage() {
	if ! apt-get install -y -qq --no-install-recommends \
		"frr=$FRR_VERSION" "frr-pythontools=$FRR_VERSION" >/tmp/apt-install-frr.log 2>&1; then
		cat /tmp/apt-install-frr.log
		echo "FAIL: frr and frr-pythontools $FRR_VERSION install"
		exit 1
	fi
}

install_all_packages() {
	local packages
	packages=$(awk '/^Package:/ { print $2 }' /srv/repo/Packages | sort -u)
	# shellcheck disable=SC2086
	if ! apt-get install -y -qq $packages >/tmp/apt-install.log 2>&1; then
		cat /tmp/apt-install.log
		echo "FAIL: the packages install"
		exit 1
	fi
}

start_vpp() {
	mkdir -p /run/vpp
	# No hugepages in a container, so every memory pool uses 4k pages.
	cat >/tmp/startup.conf <<-EOF
		unix { nodaemon cli-listen $VPP_CLI log /tmp/vpp.log }
		memory { main-heap-size 256M main-heap-page-size 4k }
		buffers { buffers-per-numa 16384 page-size 4k }
		statseg { size 32M page-size 4k }
		plugins {
		  plugin dpdk_plugin.so { disable }
		  plugin linux_cp_plugin.so { enable }
		  plugin linux_nl_plugin.so { enable }
		}
	EOF
	vpp -c /tmp/startup.conf >/tmp/vpp.out 2>&1 &

	local _
	for _ in $(seq 60); do
		if vppctl -s "$VPP_CLI" show version >/dev/null 2>&1; then
			return 0
		fi
		sleep 0.5
	done
	echo "vpp did not start:" >&2
	cat /tmp/vpp.out >&2
	return 1
}

vpp_package_matches_commit() {
	[[ $(installed_version vpp) == *"~g${VPP_COMMIT:0:7}"* ]]
}

vpp_library_list_matches_package() {
	local version list
	version=$(installed_version vpp)
	list=/out/vpp/vpp-libraries_${version//\~/.}.json
	grep -qF "\"vpp\": \"$version\"" "$list" && grep -q '"name": "dpdk", "version": "[0-9]' "$list"
}

etherip_package_matches_commit() {
	[[ $(installed_version vpp-plugin-etherip) == *".g${VPP_ETHERIP_COMMIT:0:12}+vpp"* ]]
}

# The plugin uses VPP internals, so it works only with the VPP it was built
# against.
etherip_package_needs_same_vpp() {
	local depends
	depends=$(dpkg-query --showformat='${Depends}' --show vpp-plugin-etherip)
	grep -q "vpp (= $(installed_version vpp))" <<<"$depends"
}

# Command output is captured before grep: with pipefail, `cmd | grep -q` fails
# when grep exits early and cmd gets SIGPIPE.
dpdk_has_sfc_driver() {
	local symbols
	symbols=$(strings "$PLUGIN_DIR/dpdk_plugin.so")
	grep -qx 'net_sfc_efx' <<<"$symbols"
}

vpp_reports_commit() {
	local version
	version=$(vppctl -s "$VPP_CLI" show version)
	grep -q "g${VPP_COMMIT:0:7}" <<<"$version"
}

vpp_loaded_linux_cp() {
	local plugins
	plugins=$(vppctl -s "$VPP_CLI" show plugins)
	grep -q linux_cp_plugin.so <<<"$plugins" && grep -q linux_nl_plugin.so <<<"$plugins"
}

vpp_loaded_etherip() {
	local plugins
	plugins=$(vppctl -s "$VPP_CLI" show plugins)
	grep -q etherip_plugin.so <<<"$plugins"
}

vpp_creates_etherip_tunnel() {
	local tunnels
	vppctl -s "$VPP_CLI" create etherip tunnel src 192.0.2.1 dst 192.0.2.2 instance 7 >/dev/null
	tunnels=$(vppctl -s "$VPP_CLI" show etherip tunnel)
	grep -q "etherip7 instance 7 src 192.0.2.1 dst 192.0.2.2" <<<"$tunnels"
}

# The postrm of the old package runs on an upgrade. VPP binds only the NICs
# it knows to a user-mode driver, so one bound by hand, like the Solarflare
# VF, would stay unbound after the upgrade. The container has no such NIC;
# the output shows whether the script looked for them.
vpp_upgrade_keeps_pci_drivers() {
	local output
	output=$(/var/lib/dpkg/info/vpp.postrm upgrade "$(installed_version vpp)" 2>&1)
	[[ $output != *PCI* ]]
}

vpp_package_leaves_sysctl_alone() {
	local files
	files=$(dpkg -L vpp)
	! grep -q "^/etc/sysctl.d/" <<<"$files" && ! grep -q "sysctl --system" /var/lib/dpkg/info/vpp.postinst
}

vpp_unit_has_no_network_order() {
	local unit
	unit=$(cat "$(dpkg -L vpp | grep '/systemd/system/vpp\.service$')")
	! grep -qE '^(Wants|Requires|Before|After)=.*network' <<<"$unit"
}

frr_packages_have_pinned_version() {
	[[ $(installed_version frr) == "$FRR_VERSION" && $(installed_version frr-pythontools) == "$FRR_VERSION" ]]
}

zebra_reports_version() {
	local version
	version=$(/usr/lib/frr/zebra --version)
	grep -q "zebra version ${FRR_VERSION%%-*}" <<<"$version"
}

frr_reload_runs() {
	/usr/lib/frr/frr-reload.py --help >/dev/null
}

add_local_repo
install_frr_like_portage
install_all_packages

check "frr and frr-pythontools are version $FRR_VERSION" frr_packages_have_pinned_version
check "zebra runs and reports its version" zebra_reports_version
check "frr-reload.py from frr-pythontools runs" frr_reload_runs
check "vpp package is built from $VPP_COMMIT" vpp_package_matches_commit
check "the list of the libraries in vpp is of the same version" vpp_library_list_matches_package
check "vpp-plugin-etherip package is built from $VPP_ETHERIP_COMMIT" etherip_package_matches_commit
check "vpp-plugin-etherip needs the same vpp version" etherip_package_needs_same_vpp
check "DPDK plugin includes the sfc driver" dpdk_has_sfc_driver
check "a vpp upgrade leaves the PCI drivers alone" vpp_upgrade_keeps_pci_drivers
check "vpp is not ordered against the network, so it makes no ordering cycle with cloud-init" vpp_unit_has_no_network_order
check "vpp leaves the sysctl settings to the host" vpp_package_leaves_sysctl_alone

if start_vpp; then
	check "running vpp reports the commit" vpp_reports_commit
	check "vpp loads linux-cp and linux-nl" vpp_loaded_linux_cp
	check "vpp loads the EtherIP plugin" vpp_loaded_etherip
	check "vpp creates an EtherIP tunnel" vpp_creates_etherip_tunnel
else
	check "vpp starts" false
fi

if ((failures > 0)); then
	echo "$failures check(s) failed"
	exit 1
fi
echo "all checks passed"
