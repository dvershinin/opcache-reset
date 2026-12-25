<?php
/**
 * Clearing of OPcache file caches, and the reset handler for PHP-FPM pools.
 *
 * The FastCGI client requests this file, and its name matters. With
 * opcache.validate_timestamps=0 a pool keeps running the copy of a file that it
 * has cached. Up to 2.4.3 the handler was in opcache-reset.php and did not clear
 * the file cache, so a pool that has cached that one would never get to run a
 * newer handler of the same name. No release before 2.5.0 had this file.
 *
 * It runs without WordPress, so nothing in here may use a WordPress function.
 *
 * @package opcache-reset
 */

// Handle direct FastCGI OPcache reset request.
// This param can ONLY be set via direct FastCGI connection to PHP-FPM.
// nginx/Apache never forward arbitrary custom CGI params - only HTTP_* headers.
// phpcs:ignore WordPress.Security.ValidatedSanitizedInput.InputNotValidated -- Checking existence only.
if ( isset( $_SERVER['GPS_OPCACHE_RESET_INTERNAL'] ) && '1' === $_SERVER['GPS_OPCACHE_RESET_INTERNAL'] ) {
	if ( function_exists( 'opcache_reset' ) ) {
		// Files first: after a reset, shared memory refills from the pool's file cache.
		$gps_opcache_cleared = gps_opcache_clear_file_cache( ini_get( 'opcache.file_cache' ) );
		// A file-only pool has no shared memory; opcache_reset() always fails there.
		if ( ! gps_opcache_ini_flag( 'opcache.file_cache_only' ) ) {
			$gps_opcache_reset = opcache_reset();
			if ( ! $gps_opcache_reset && function_exists( 'opcache_get_status' ) ) {
				$gps_opcache_status = opcache_get_status( false );
				$gps_opcache_reset  = is_array( $gps_opcache_status ) && ( ! empty( $gps_opcache_status['restart_pending'] ) || ! empty( $gps_opcache_status['restart_in_progress'] ) );
			}
			$gps_opcache_cleared = $gps_opcache_cleared && $gps_opcache_reset;
		}
		echo $gps_opcache_cleared ? 'OK' : 'RESET_FAILED';
	} else {
		echo 'NO_OPCACHE';
	}
	exit;
}

// Prevent direct access.
//
// This MUST stay below the FastCGI handler above: that handler is deliberately
// reachable with WordPress not loaded, which is the entire point of the direct
// FastCGI reset path. PHP declares the functions below before it runs anything.
if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

/**
 * Whether a boolean PHP setting is on.
 *
 * A quoted "off", as in php_admin_value[...] = "off", reaches PHP as that very
 * string, which is truthy.
 *
 * The name has to be a parameter. OPcache replaces ini_get( 'opcache.file_cache_only' )
 * with the value it had when the script was compiled, and a pool that shares its
 * file cache with WP-CLI loads scripts that were compiled by WP-CLI.
 *
 * @param string $name Name of the setting.
 * @return bool
 */
function gps_opcache_ini_flag( $name ) {
	return filter_var( ini_get( $name ), FILTER_VALIDATE_BOOLEAN );
}

/**
 * Whether PHP has all of these functions, i.e. none is in disable_functions.
 *
 * Calling one that is missing is a fatal error on PHP 8. The names have to be
 * parameters for the same reason as in gps_opcache_ini_flag().
 *
 * @param string[] $names Names of the functions.
 * @return bool
 */
function gps_opcache_has_functions( $names ) {
	foreach ( $names as $name ) {
		if ( ! function_exists( $name ) ) {
			return false;
		}
	}

	return true;
}

/**
 * Names of the entries in a directory.
 *
 * @param string $directory Directory to list.
 * @param bool   $readable  Set to false when the directory cannot be read or is gone.
 * @return string[]
 */
function gps_opcache_list_directory( $directory, &$readable = true ) {
	// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- The failure is handled right here.
	$names = @scandir( $directory );
	if ( false === $names ) {
		$readable = false;
		return array();
	}

	return array_diff( $names, array( '.', '..' ) );
}

/**
 * Whether a tree holds nothing but directories and regular *.bin files.
 *
 * Whatever cannot be read, or is deleted by another worker meanwhile, is skipped.
 *
 * @param string $path         Top of the tree.
 * @param bool   $script_found Set to true when one of the files carries the header of OPcache.
 * @return bool False if there is anything else in it, such as a symlink.
 */
function gps_opcache_holds_only_scripts( $path, &$script_found ) {
	// Never follows a symlink: this is an lstat().
	// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- The failure is handled below.
	$type = @filetype( $path );

	if ( 'file' === $type && '.bin' === substr( $path, -4 ) ) {
		if ( ! $script_found ) {
			// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged, WordPress.WP.AlternativeFunctions.file_get_contents_file_get_contents -- A local file; an unreadable one proves nothing.
			$script_found = "OPCACHE\0" === @file_get_contents( $path, false, null, 0, 8 );
		}
		return true;
	}

	if ( 'dir' !== $type ) {
		return false === $type;
	}

	$only_scripts = true;
	foreach ( gps_opcache_list_directory( $path ) as $name ) {
		// No early exit: the one script that proves whose tree this is may come last.
		$only_scripts = gps_opcache_holds_only_scripts( "{$path}/{$name}", $script_found ) && $only_scripts;
	}

	return $only_scripts;
}

/**
 * Delete the scripts of OPcache in a tree, and the directories that are empty after that.
 *
 * Nothing else is ever deleted, no matter what the tree turns out to hold by
 * now. A failure does not stop it: every other stale script still has to go.
 *
 * @param string $path   Top of the tree.
 * @param bool   $shared Whether the tree also holds something that is not OPcache's. Then a *.bin
 *                       file has to prove by its header that it is.
 * @return bool Whether PHP cannot load any script from the tree any more.
 */
function gps_opcache_delete_scripts( $path, $shared ) {
	// Never follows a symlink: this is an lstat().
	// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- The failure is handled below.
	$type = @filetype( $path );

	if ( 'dir' === $type ) {
		// Not is_readable(): that asks for the real user, who is still root in gps_opcache_clear_entry_as_owner().
		$deleted = true;
		$names   = gps_opcache_list_directory( $path, $deleted );
		foreach ( $names as $name ) {
			$deleted = gps_opcache_delete_scripts( "{$path}/{$name}", $shared ) && $deleted;
		}

		// In a shared tree, a directory that was empty before can be anybody's.
		if ( $names || ! $shared ) {
			// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- It has to fail for a directory that is not empty.
			@rmdir( $path );
		}

		return $deleted || ! file_exists( $path );
	}

	if ( 'file' !== $type || '.bin' !== substr( $path, -4 ) ) {
		// Gone, or not a script. Only a symlink could still lead PHP to one.
		return 'link' !== $type;
	}

	if ( $shared ) {
		// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged, WordPress.WP.AlternativeFunctions.file_get_contents_file_get_contents -- A local file; the failure is handled right here.
		$header = @file_get_contents( $path, false, null, 0, 8 );
		if ( "OPCACHE\0" !== $header ) {
			// PHP does not load it, unless it is a script that only this process may not read.
			return false !== $header || ! file_exists( $path );
		}
	}

	// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- The result is checked below.
	@unlink( $path );

	return ! file_exists( $path );
}

/**
 * Clear one top-level entry of a file cache directory, if it is OPcache's.
 *
 * @param string $path    Path of the entry.
 * @param bool   $retired Whether its name is not that of a system id, but what a reset made of one.
 * @return bool Whether PHP cannot load any old script from it any more.
 */
function gps_opcache_clear_entry( $path, $retired ) {
	$script_found = false;
	$only_scripts = gps_opcache_holds_only_scripts( $path, $script_found );

	if ( $retired ) {
		// Left by a reset that was interrupted, or that was not allowed to delete everything.
		// Its scripts may be gone already, so do not ask for proof beyond its name.
		if ( $only_scripts ) {
			gps_opcache_delete_scripts( $path, false );
		}
		// PHP never looks there, so whatever cannot be deleted does no harm.
		return true;
	}

	if ( ! $script_found ) {
		// Not OPcache's.
		return true;
	}

	if ( $only_scripts ) {
		// Move it out of the way at once, so that no request loads from a half-deleted tree.
		$retired_path = $path . '.rm.' . hash( 'crc32b', uniqid( '', true ) );
		// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- The failure is handled below.
		if ( @rename( $path, $retired_path ) ) {
			gps_opcache_delete_scripts( $retired_path, false );
			return true;
		}
		// The directory is read-only, or an overlay filesystem rejected the rename with EXDEV.
	}

	return gps_opcache_delete_scripts( $path, ! $only_scripts );
}

/**
 * Become root again after gps_opcache_clear_entry_as_owner().
 *
 * The global is the effective group that root had, for as long as this process
 * works as somebody else. Otherwise it is false, or null if it never did.
 *
 * Do not turn it into a static variable, and do not use any in this file. With a
 * file cache, PHP 7.4 gets those wrong when OPcache restarts at the same time: of
 * many concurrent resets, every fifth died from a fatal error.
 */
function gps_opcache_switch_back() {
	global $gps_opcache_root_group;

	if ( is_int( $gps_opcache_root_group ) && posix_seteuid( 0 ) && posix_setegid( $gps_opcache_root_group ) ) {
		$gps_opcache_root_group = false;
	}
}

/**
 * Clear an entry with the privileges of its owner, if this process is root and the owner is not.
 *
 * The owner can swap a directory in it for a symlink at any moment, and PHP has no
 * openat() to notice that. As the owner, the process then cannot delete anything
 * elsewhere that the owner could not delete without its help.
 *
 * @param string $path    Path of the entry.
 * @param bool   $retired See gps_opcache_clear_entry().
 * @return bool Whether PHP cannot load any old script from it any more.
 */
function gps_opcache_clear_entry_as_owner( $path, $retired ) {
	global $gps_opcache_root_group;

	// The owner of the entry itself, not of what a symlink points at.
	// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- The failure is handled right here.
	$stat = @lstat( $path );
	if ( ! $stat ) {
		// Gone by now. Or, with open_basedir, a symlink that leads out of it.
		return $retired || ! ini_get( 'open_basedir' );
	}

	if ( is_link( $path ) ) {
		// Not OPcache's, so it stays. But PHP would follow it.
		return $retired || ! is_dir( $path );
	}

	if (
		0 === $stat['uid']
		|| ! gps_opcache_has_functions( array( 'posix_geteuid', 'posix_getegid', 'posix_seteuid', 'posix_setegid' ) )
		|| 0 !== posix_geteuid()
	) {
		return gps_opcache_clear_entry( $path, $retired );
	}

	if ( null === $gps_opcache_root_group ) {
		// A fatal error skips the `finally` below, and a PHP-FPM worker lives on after one.
		register_shutdown_function( 'gps_opcache_switch_back' );
	}

	$gps_opcache_root_group = posix_getegid();
	try {
		return posix_setegid( $stat['gid'] ) && posix_seteuid( $stat['uid'] ) && gps_opcache_clear_entry( $path, $retired );
	} finally {
		gps_opcache_switch_back();
	}
}

/**
 * Remove OPcache's own entries from a file cache directory.
 *
 * The directory may be shared (opcache.file_cache=/tmp), so it stays as it is,
 * and so does everything in it that is not provably an entry of OPcache:
 * <system id>/<script path>.bin, or <system id>phar:/<archive>/<script path>.bin
 * for a script inside a phar. The system id is 32 lowercase hex characters.
 *
 * @param string|false $directory Value of opcache.file_cache in the process that owns the cache.
 * @return bool Whether PHP cannot load any old entry from it any more.
 */
function gps_opcache_clear_file_cache( $directory ) {
	global $gps_opcache_root_group;

	if ( ! $directory ) {
		return true;
	}

	// Everything that the clearing calls, so that it does not break off halfway. The posix
	// functions are optional, see gps_opcache_clear_entry_as_owner().
	$functions = array(
		'array_diff',
		'clearstatcache',
		'file_exists',
		'file_get_contents',
		'filetype',
		'hash',
		'ini_get',
		'is_dir',
		'is_int',
		'is_link',
		'lstat',
		'preg_match',
		'register_shutdown_function',
		'rename',
		'rmdir',
		'scandir',
		'substr',
		'uniqid',
		'unlink',
	);
	if ( ! gps_opcache_has_functions( $functions ) ) {
		return false;
	}

	if ( is_int( $gps_opcache_root_group ) ) {
		// An earlier call could not become root again. Touch nothing as the wrong user.
		return false;
	}

	// PHP remembers the last lstat(), and an entry may have a new owner since an earlier call.
	clearstatcache();

	if ( ! is_dir( $directory ) ) {
		// Outside of open_basedir even an existing directory looks like a missing one.
		return ! ini_get( 'open_basedir' );
	}

	$entries = array();
	try {
		// Not scandir(): a shared directory can hold more names than fit in memory.
		foreach ( new FilesystemIterator( $directory ) as $item ) {
			// The second part is what gps_opcache_clear_entry() adds to the name.
			if ( preg_match( '/^[0-9a-f]{32}(phar:)?(\.rm\.[0-9a-f]{8})?$/D', $item->getFilename(), $matches ) ) {
				$entries[ $item->getPathname() ] = isset( $matches[2] );
			}
		}
	} catch ( UnexpectedValueException $exception ) {
		// This process may not list the directory, so old entries may well be in it.
		return false;
	}

	$cleared = true;
	foreach ( $entries as $path => $retired ) {
		$cleared = gps_opcache_clear_entry_as_owner( $path, $retired ) && $cleared;
		if ( is_int( $gps_opcache_root_group ) ) {
			return false;
		}
	}

	return $cleared;
}
