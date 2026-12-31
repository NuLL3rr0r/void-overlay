#!/usr/bin/env bash

# XBPS stores the stage inside each remote repodata archive. Ask XBPS which
# repositories are enabled and whether it could parse them, ignoring local
# build outputs and stale indexes from repositories that are no longer used.
overlay_repo_digest() (
	set -o pipefail
	export LC_ALL=C
	local root=$1 arch=$2 listing count uri rest dir index
	local -a indexes=()
	if [[ -z $arch || ! -r $root/.xbps_chroot_init || $(<"$root/.xbps_chroot_init") != "$arch" ]]; then
		echo "Expected native XBPS architecture '$arch' in $root/.xbps_chroot_init" >&2
		exit 1
	fi
	listing=$(XBPS_ARCH="$arch" XBPS_TARGET_ARCH="$arch" xbps-query -r "$root" -C etc/xbps.d -L) || {
		echo "Cannot list enabled $arch repositories under $root" >&2
		exit 1
	}
	cd "$root/var/db/xbps" || exit 1
	while read -r count uri rest; do
		case $uri in
			/*) continue ;;
			http://*|https://*|ftp://*) ;;
			*) echo "Unexpected xbps-query -L entry: $count $uri $rest" >&2; exit 1 ;;
		esac
		# lib/repo_sync.c: xbps_get_remote_repo_string
		dir=${uri//[.:\/]/_}
		index=$dir/$arch-repodata
		if [[ ! -f $index || ! -s $index || ! -r $index || -L $dir || -L $index || ! $count =~ ^[0-9]+$ ]]; then
			echo "Missing, empty, unreadable or invalid XBPS index for $uri at $PWD/$index (query count $count). Check repository sync and layout." >&2
			exit 1
		fi
		indexes+=("$index")
	done <<< "$listing"
	(( ${#indexes[@]} )) || { echo "No enabled remote XBPS repositories for $arch" >&2; exit 1; }
	sha256sum -- "${indexes[@]}" | sort | sha256sum | cut -d ' ' -f1
)

# xbps-src installs the native chroot's dependencies before pre-fetch.
# Include transitive and base packages, excluding descriptions and list order.
hook() {
	local manifest="$CCACHE_DIR/overlay-$pkgname.deps" current=/host/current.deps
	[[ $CCACHE_DIR == /host/ccache && -w $CCACHE_DIR ]] ||
		msg_error "Expected writable /host/ccache for dependency manifest\n"
	local digest expected
	expected=$(cat /host/resolved-repodata) && [[ $expected =~ ^[0-9a-f]{64}$ ]] ||
		msg_error "$pkgname: missing or invalid resolver repository fingerprint\n"
	digest=$(overlay_repo_digest / "${XBPS_MACHINE:-}") ||
		msg_error "$pkgname: cannot read XBPS repository indexes\n"
	if [[ $digest != "$expected" ]]; then
		echo "::notice::$pkgname: Void repository indexes changed since resolution. Checking installed dependency versions against any existing checkpoint."
	fi
	(set -o pipefail; LC_ALL=C xbps-query -l | cut -d ' ' -f1,2 | LC_ALL=C sort > "$current") ||
		msg_error "$pkgname: cannot query installed build dependencies\n"
	[[ -s $current ]] || msg_error "$pkgname: empty dependency manifest\n"
	if [[ -e $manifest ]]; then
		diff -u --label checkpoint --label current "$manifest" "$current" ||
			msg_error "$pkgname: build dependencies changed since checkpoint. Start with a fresh cache.\n"
	else
		cp "$current" "$manifest" || msg_error "$pkgname: cannot save dependency manifest\n"
	fi
	echo "$pkgname: $(wc -l < "$current") installed packages in dependency manifest"
	sha256sum "$manifest"
}
