#!/usr/bin/env bash

# Loaded only by the disposable CI checkout's xbps-src pre-build hook.
hook() {
	local tool path lock="$CCACHE_DIR/overlay-$pkgname.tools"
	echo "Overlay build: $pkgname"
	[[ $CCACHE_DIR == /host/ccache && -w $CCACHE_DIR ]] ||
		msg_error "Expected writable /host/ccache\n"
	ccache --show-config
	ccache --show-stats -v

	# The Void mirror is rolling. Fail closed on compiler drift across jobs.
	for tool in ccache gcc g++ clang clang++ ld.lld rustc ninja make; do
		[[ -x /usr/bin/$tool ]] || continue
		sha256sum "/usr/bin/$tool"
		"/usr/bin/$tool" --version
	done > /host/toolchain
	cat /host/toolchain
	if [[ -e $lock ]] && ! cmp "$lock" /host/toolchain; then
		msg_error "Toolchain changed. Start a fresh cache.\n"
	fi
	cp /host/toolchain "$lock"

	for tool in gcc g++ clang clang++; do
		[[ -x /usr/bin/$tool ]] || continue
		path=$(command -v "$tool")
		echo "$tool -> $path -> $(readlink -f "$path")"
		[[ $path -ef /usr/bin/ccache ]] || msg_error "$tool bypasses ccache\n"
	done

	# Wrap only build drivers, after configure. Keep compiler wrappers intact.
	for tool in ninja make; do
		[[ -x /usr/bin/$tool && ! -e $XBPS_WRAPPERDIR/$tool ]] || continue
		install -m755 /void-packages/ci-driver "$XBPS_WRAPPERDIR/$tool"
	done
	hash -r
}
