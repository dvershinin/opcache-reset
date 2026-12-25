<?php
/**
 * Look into, and tamper with, an OPcache file cache directory.
 *
 * Used by pool-info.php inside the PHP-FPM pools and by the test-control.php MU
 * plugin inside the WordPress containers.
 */

// PHP starts every cache file with these 8 bytes, followed by its system id.
const GPS_TEST_SCRIPT = "OPCACHE\0fixture";

/**
 * Describe everything below a directory. An item is untouched if its description is the same.
 *
 * @param string $directory Directory to walk.
 * @param string $prefix    Prepended to the names.
 * @return string[] Descriptions by relative path.
 */
function gps_test_tree( $directory, $prefix = '' ) {
	$tree = array();
	foreach ( array_diff( @scandir( $directory ) ?: array(), array( '.', '..' ) ) as $name ) {
		$path = "$directory/$name";
		$stat = lstat( $path );
		$type = filetype( $path );
		$data = array( 'file' => 'md5_file', 'link' => 'readlink' )[ $type ] ?? 'strval';

		$tree[ $prefix . $name ] = sprintf(
			'%s %o %d:%d inode=%d mtime=%d %s',
			$type,
			$stat['mode'] & 07777,
			$stat['uid'],
			$stat['gid'],
			$stat['ino'],
			$stat['mtime'],
			$data( $path )
		);
		if ( 'dir' === $type ) {
			$tree += gps_test_tree( $path, "$prefix$name/" );
		}
	}
	return $tree;
}

/**
 * Put things into a cache directory that OPcache did not create, so that no reset may touch them.
 *
 * @param string $directory The cache directory.
 * @return string[][] Top-level names. `mixed` ones also hold an old.php.bin that is OPcache's and
 *                    has to go, everything else stays as it is.
 */
function gps_test_plant( $directory ) {
	$id    = str_repeat( 'a', 31 );
	$files = array(
		'notes.txt'                     => 'mine',
		'sessions/sess_1'               => 'mine',
		// Valid cache files, but nowhere near a system id.
		'backup/old.php.bin'            => GPS_TEST_SCRIPT,
		// Look-alikes: the name of a system id, or of what a reset leaves behind, with other content.
		"{$id}1/www/old.php.bin"        => GPS_TEST_SCRIPT,
		"{$id}1/www/photo.jpg"          => 'mine',
		"{$id}1/www/firmware.bin"       => 'mine',
		"{$id}2/www/old.php.bin"        => GPS_TEST_SCRIPT,
		"{$id}3/firmware.bin"           => 'mine',
		"{$id}3/www/photo.jpg"          => 'mine',
		"{$id}4"                        => 'mine',
		"{$id}5phar:/www/old.php.bin"   => GPS_TEST_SCRIPT,
		"{$id}5phar:/www/readme.txt"    => 'mine',
		"{$id}6.rm.0123abcd/notes.txt"  => 'mine',
		// Names that are almost right.
		"{$id}/www/old.php.bin"         => GPS_TEST_SCRIPT,
		"{$id}A/www/old.php.bin"        => GPS_TEST_SCRIPT,
		"{$id}7.rm/www/old.php.bin"     => GPS_TEST_SCRIPT,
	);
	foreach ( $files as $file => $content ) {
		if ( ! is_dir( dirname( "$directory/$file" ) ) ) {
			mkdir( dirname( "$directory/$file" ), 0700, true );
		}
		file_put_contents( "$directory/$file", $content );
	}

	symlink( 'sessions', "$directory/link" );
	// A script by name, but a symlink to one.
	symlink( '../../backup/old.php.bin', "$directory/{$id}2/www/link.php.bin" );
	// Followed, it would pass for a system id directory full of scripts.
	symlink( 'backup', "$directory/{$id}8" );
	// Empty: there is nothing stale in it, and it can be anybody's.
	mkdir( "$directory/{$id}9/www", 0700, true );
	mkdir( "$directory/{$id}1/empty" );
	// PHP leaves the socket file behind.
	fclose( stream_socket_server( "unix://$directory/pool.sock" ) );

	$names = array( 'link', 'pool.sock', "{$id}8", "{$id}9" );
	foreach ( array_keys( $files ) as $file ) {
		$names[] = explode( '/', $file )[0];
	}
	$mixed = array( "{$id}1", "{$id}2", "{$id}5phar:" );
	return array(
		'untouched' => array_values( array_diff( array_unique( $names ), $mixed ) ),
		'mixed'     => $mixed,
	);
}

/**
 * The entries in a cache directory that PHP loads scripts from.
 *
 * @param string $directory The cache directory.
 * @return string[] Their paths.
 */
function gps_test_live_entries( $directory ) {
	return preg_grep( '#/[0-9a-f]{32}(phar:)?$#D', glob( "$directory/*" ) );
}

/**
 * Remove top-level items of a cache directory, readable or not.
 *
 * @param string   $directory The cache directory.
 * @param string[] $names     Their names.
 */
function gps_test_remove( $directory, $names ) {
	foreach ( $names as $name ) {
		$path = escapeshellarg( "$directory/$name" );
		exec( "[ -L $path ] || chmod -R u+rwX $path; rm -rf -- $path" );
	}
}
