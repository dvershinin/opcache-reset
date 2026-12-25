<?php
/**
 * Report the OPcache state of the PHP-FPM pool that runs this script, as JSON.
 *
 * Requested over FastCGI by the tests; the pools blacklist the plugin directory,
 * so this file never shows up in the cache it describes.
 *
 * With ?action= in the query string, first change something in the file cache:
 * - plant:   add what OPcache did not create, listed in `planted`
 * - pollute: add files to every live entry that others leave behind there
 * - link:    add a symlink to every live entry, to a directory next to it that holds a script
 * - detour:  replace every live entry with a symlink to itself elsewhere
 * - give:    make the owner of the directory own every live entry (takes root)
 * - lock:    add a subdirectory to every live entry that the pool cannot read
 * - unlock:  make those readable, wherever they are by now
 * - compile: have a PHP CLI with a file-only cache in the same directory cache the plugin
 * - remove:  delete what `names[]` lists
 * - flush:   delete everything, and reset the shared memory
 */

require __DIR__ . '/cache-directory.php';

clearstatcache();

$directory = ini_get( 'opcache.file_cache' );
$exists    = $directory && is_dir( $directory );
$planted   = null;

switch ( $_GET['action'] ?? '' ) {
	case 'plant':
		$planted = gps_test_plant( $directory );
		break;

	case 'pollute':
		foreach ( gps_test_live_entries( $directory ) as $entry ) {
			// Of NFS, of the macOS Finder, and of an rsync that was interrupted.
			foreach ( array( 'var/www/html/.nfs0001', '.DS_Store', 'var/.www.php.bin.Xq3b1Z' ) as $file ) {
				file_put_contents( "$entry/$file", 'mine' );
			}
		}
		break;

	case 'link':
		mkdir( "$directory/elsewhere" );
		file_put_contents( "$directory/elsewhere/old.php.bin", GPS_TEST_SCRIPT );
		foreach ( gps_test_live_entries( $directory ) as $entry ) {
			symlink( "$directory/elsewhere", "$entry/link" );
		}
		break;

	case 'detour':
		mkdir( "$directory/elsewhere" );
		foreach ( gps_test_live_entries( $directory ) as $entry ) {
			rename( $entry, "$directory/elsewhere/" . basename( $entry ) );
			symlink( 'elsewhere/' . basename( $entry ), $entry );
		}
		break;

	case 'give':
		foreach ( gps_test_live_entries( $directory ) as $entry ) {
			exec( 'chown -R ' . fileowner( $directory ) . ':' . filegroup( $directory ) . ' ' . escapeshellarg( $entry ) );
		}
		break;

	case 'lock':
		foreach ( gps_test_live_entries( $directory ) as $entry ) {
			mkdir( "$entry/locked" );
			file_put_contents( "$entry/locked/old.php.bin", GPS_TEST_SCRIPT );
			chmod( "$entry/locked", 0 );
		}
		break;

	case 'unlock':
		foreach ( glob( "$directory/*/locked" ) as $locked ) {
			chmod( $locked, 0700 );
		}
		break;

	case 'compile':
		// The rest of the configuration is the one of the pool.
		exec( 'php -d opcache.enable_cli=1 -d opcache.file_cache_only=1 ' . escapeshellarg( dirname( __DIR__, 2 ) . '/opcache-reset.php' ) );
		break;

	case 'remove':
		gps_test_remove( $directory, $_GET['names'] );
		break;

	case 'flush':
		gps_test_remove( $directory, array_diff( scandir( $directory ), array( '.', '..' ) ) );
		opcache_reset();
		break;
}

clearstatcache();

$status = opcache_get_status( false );
$tree   = $exists ? gps_test_tree( $directory ) : array();

header( 'Content-Type: application/json' );
echo json_encode(
	array(
		'file_cache'      => $directory,
		// What PHP made of the setting, and the setting as it is written.
		'file_cache_only' => opcache_get_configuration()['directives']['opcache.file_cache_only'],
		'only_setting'    => ini_get( 'opcache.file_cache_only' ),
		'exists'          => $exists,
		'mode'            => $exists ? sprintf( '%04o', fileperms( $directory ) & 07777 ) : null,
		'uid'             => $exists ? fileowner( $directory ) : null,
		'gid'             => $exists ? filegroup( $directory ) : null,
		'inode'           => $exists ? fileinode( $directory ) : null,
		'parent_writable' => is_writable( dirname( $directory ) ),
		'process_uid'     => posix_geteuid(),
		'process_gid'     => posix_getegid(),
		'bin_files'       => count( preg_grep( '/\.bin$/', array_keys( $tree ) ) ),
		'planted'         => $planted,
		// An object, also when it is empty.
		'tree'            => (object) $tree,
		// Absent in a file-only pool: it has no shared memory to restart.
		'manual_restarts' => $status['opcache_statistics']['manual_restarts'] ?? null,
	)
);
