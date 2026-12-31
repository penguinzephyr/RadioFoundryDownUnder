#!/bin/sh
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The RadioFoundry Authors
#
# Down Under's tools on every radio: builds each board with CONFIG_DU_TOOLS=y and reports whether the image fits, how
# full it is, whether every task's stack fits (make stack-check), and which tools ended up on (docs/build-config.md, Down Under tools). A board's DU_MAKE_ROOM
# (boards/<board>/config.mk) is what it gives up to fit.
#
#   tools/du_fit.sh                      every board whose toolchain this machine has
#   tools/du_fit.sh <board> <board>      these boards only (tools/boards.py list)
#   ARM_GCC_DIR=/opt/arm/bin/ tools/du_fit.sh    a toolchain other than the one on PATH (as make takes it)
#   JOBS=4 tools/du_fit.sh               parallel make jobs (default: the CPU count)
#   KEEP=1 tools/du_fit.sh               keep the build trees (build/du-<board>; removed by default once reported)
#   tools/du_fit.sh -- CONFIG_PAGER_TX=y   anything after -- goes to every make (here: the transmitting tool too)
#
# Exit status: 0 when every board built fits, 1 when one didn't build or doesn't fit, 2 for bad arguments.
set -u
cd "$(dirname "$0")/.." || exit 2

JOBS=${JOBS:-$(nproc 2>/dev/null || echo 2)}
TOOLS="POCSAG PAGER_TRIGGER P25_DISCOVERY SIGNAL_FINDER WATERFALL ACARS SYSTEM_STATS SMARTSCAN PAGER_TX"

boards=""
extra=""
while [ $# -gt 0 ]; do
	case $1 in
	--) shift; extra="$*"; break ;;
	-h|--help) sed -n '4,16p' "$0"; exit 0 ;;
	-*) echo "du_fit: unknown option $1" >&2; exit 2 ;;
	*) [ -f "boards/$1/board.mk" ] || { echo "du_fit: no board $1" >&2; exit 2; }; boards="$boards $1" ;;
	esac
	shift
done
[ -n "$boards" ] || boards=$(ls boards/*/board.mk | cut -d/ -f2)

# The board's platform (a board.mk may include another board's), and whether this machine has its compiler: the
# [toolchain] cc of platform/<platform>/platform.toml, in ARM_GCC_DIR or CSKY_GCC_DIR when set, else on PATH
board_platform()
{
	mk="boards/$1/board.mk"
	while [ -f "$mk" ]; do
		p=$(sed -n 's/^PLATFORM *:= *//p' "$mk")
		[ -n "$p" ] && { echo "$p"; return; }
		mk=$(sed -n 's/^include \(boards\/[^ ]*board\.mk\)/\1/p' "$mk" | head -n 1)
	done
}
have_toolchain()
{
	platform=$(board_platform "$1")
	cc=$(sed -n 's/^cc *= *"\(.*\)"/\1/p' "platform/$platform/platform.toml" 2>/dev/null | head -n 1)
	[ -n "$cc" ] || return 1
	case $cc in
	csky*) dir=${CSKY_GCC_DIR:-} ;;
	*) dir=${ARM_GCC_DIR:-} ;;
	esac
	command -v "$dir$cc" >/dev/null 2>&1
}

status=0
printf '%-10s %-6s %-26s %s\n' board fits memory "tools on (made room by turning off)"
for b in $boards; do
	if ! have_toolchain "$b"; then
		printf '%-10s %-6s %s\n' "$b" skip "no toolchain for its platform here"
		continue
	fi
	out="build/du-$b"
	log="build/du-$b.log"
	mkdir -p build
	# shellcheck disable=SC2086
	make -j"$JOBS" BOARD="$b" BUILD="$out" CONFIG_DU_TOOLS=y $extra all stack-check >"$log" 2>&1
	rc=$?
	mem=$(grep -E '^ +(FLASH|RAM|APP|ROM|SRAM)[A-Z_]*:' "$log" | awk '{print $1 $(NF)}' | tr '\n' ' ')
	over=$(grep -o "region .* overflowed by [0-9]* bytes" "$log" | head -n 2 | tr '\n' ' ')
	stacks=$(grep -o "^stack check [a-z0-9_]*: .*" "$log" | tail -n 1 | sed 's/^stack check [a-z0-9_]*: //')
	on=""
	if [ -f "$out/flags" ]; then
		for t in $TOOLS; do
			grep -q -- "-DCONFIG_$t=1" "$out/flags" && on="$on $t"
		done
	fi
	room=$(sed -n 's/^DU_MAKE_ROOM *+= *\([A-Z0-9_]*\).*/\1/p' "boards/$b/config.mk" 2>/dev/null | tr '\n' ' ')
	if [ $rc -eq 0 ]; then
		printf '%-10s %-6s %-26s %s\n' "$b" yes "$mem" "${on# }${room:+ (off: ${room% })}"
		[ -n "${KEEP:-}" ] || rm -rf "$out"
	else
		status=1
		printf '%-10s %-6s %-26s %s\n' "$b" NO "${over:-$mem}" "${stacks:+stacks: $stacks; }see $log"
	fi
done
exit $status
