<?php
/**
 * Plugin Name: OPcache Reset
 * Plugin URI: http://wordpress.org/plugins/opcache-reset/
 * Description: Automatic reset of OPcache
 * Version: 2.4.3
 * Requires at least: 5.0
 * Requires PHP: 7.4
 * Author: Danila Vershinin
 * Author URI: https://www.getpagespeed.com/
 * License: GPL2
 * License URI: https://www.gnu.org/licenses/gpl-2.0.html
 */

// Holds the reset handler for PHP-FPM, which runs without WordPress, so this has to
// come before the ABSPATH check. Up to 2.4.3 the FastCGI client requested the file
// that you are looking at, and such a client is answered as well.
require_once __DIR__ . '/opcache-file-cache.php';

// Prevent direct access.
if ( ! defined( 'ABSPATH' ) ) {
	exit;
}

if ( is_admin() ) {
	if ( ! ( defined( 'DOING_AJAX' ) && DOING_AJAX ) ) {
		// We are in admin mode: notices and such are handled here
		require_once __DIR__ . '/opcache-admin.php';
	}
}

// Load WP-CLI commands.
if ( defined( 'WP_CLI' ) && WP_CLI ) {
	require_once __DIR__ . '/opcache-cli.php';
}

/**
 * Clear the file caches named by GPS_OPCACHE_RESET_EXTRA_FILE_CACHE in wp-config.php.
 *
 * WP-CLI and cron can have a file cache that this process knows nothing about.
 * The constant holds its absolute path, or an array of them.
 */
function gps_opcache_clear_extra_file_caches() {
	if ( ! defined( 'GPS_OPCACHE_RESET_EXTRA_FILE_CACHE' ) ) {
		return;
	}

	$own_directory = ini_get( 'opcache.file_cache' );
	$own_directory = $own_directory ? realpath( $own_directory ) : false;

	foreach ( array_filter( (array) constant( 'GPS_OPCACHE_RESET_EXTRA_FILE_CACHE' ) ) as $directory ) {
		if ( ! is_string( $directory ) || ! path_is_absolute( $directory ) ) {
			_doing_it_wrong(
				__FUNCTION__,
				sprintf(
					/* translators: 1: constant name, 2: directory path */
					esc_html__( '%1$s names %2$s, which is not an absolute path. It was ignored.', 'opcache-reset' ),
					'GPS_OPCACHE_RESET_EXTRA_FILE_CACHE',
					esc_html( is_string( $directory ) ? $directory : gettype( $directory ) )
				),
				'2.5.0'
			);
			continue;
		}

		// A directory that does not exist yet is no mistake, and the own one was cleared just before.
		$path = realpath( $directory );
		if ( false !== $path && $path !== $own_directory ) {
			gps_opcache_clear_file_cache( $path );
		}
	}
}

/**
 * Reset OPCache using different approach depending on the caller context (e.g. cron vs. web)
 */
function gps_opcache_reset() {

	if ( ! function_exists( 'opcache_reset' ) ) {
		// Bail if extension is not loaded
		return;
	}

	if ( empty( ini_get( 'opcache.enable' ) ) ) {
		// Do not try doing anything if OPcache is loaded but disabled
		return;
	}

	if ( ! empty( ini_get( 'opcache.restrict_api' ) ) && strpos( __FILE__, ini_get( 'opcache.restrict_api' ) ) !== 0 ) {
		return;
	}

	// https://www.getpagespeed.com/server-setup/php/zend-opcache
	// Follow the principles of reliable file cache clearing from this article
	$file_cache_dir = ini_get( 'opcache.file_cache' );
	$cleared        = gps_opcache_clear_file_cache( $file_cache_dir );
	if ( $cleared && $file_cache_dir && ! file_exists( $file_cache_dir ) && gps_opcache_has_functions( array( 'mkdir' ) ) ) {
		// PHP does not create it, and caches nothing in files without it.
		// phpcs:ignore WordPress.PHP.NoSilencedErrors.Discouraged -- Another worker may create it concurrently.
		@mkdir( $file_cache_dir, 0777, true );
	}

	gps_opcache_clear_extra_file_caches();

	// We are in PHP-FPM context and not file cache only
	if ( php_sapi_name() !== 'cli' && ! gps_opcache_ini_flag( 'opcache.file_cache_only' ) ) {
		opcache_reset();
	}

	// A CLI process cannot reset PHP-FPM's shared-memory cache directly, so send
	// the reset to FPM over FastCGI using the socket from .cachetool.yml.
	require_once __DIR__ . '/opcache-fastcgi.php';
	$config_path = gps_find_cachetool_config();
	if ( $config_path ) {
		$config = gps_parse_cachetool_yml( $config_path );
		if ( $config ) {
			gps_fastcgi_opcache_reset( $config['fastcgi'], $config['fastcgi_chroot'] );
		}
	}
}


// Reset OPcache after plugin/theme/core updates (files are modified on disk).
// Note: Activation/deactivation/theme-switch don't need cache clear since files aren't modified.
add_action( 'upgrader_process_complete', 'gps_opcache_reset', PHP_INT_MAX - 1, 2 );

// Reset OPcache after a plugin is deleted/uninstalled (files are removed from disk).
// Important when opcache.validate_timestamps=0 to prevent serving cached deleted files.
add_action( 'deleted_plugin', 'gps_opcache_reset', PHP_INT_MAX - 1, 2 );
