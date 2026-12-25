=== OPcache Reset ===
Tags: PHP, Zend, OPcache, cache, WP-CLI
Requires at least: 5.0
Tested up to: 7.2
Requires PHP: 7.4
Stable tag: 2.5.0
License: GPLv2 or later
Donate link: https://github.com/sponsors/dvershinin
Plugin URI: https://www.getpagespeed.com/wordpress-opcache-reset

Automatic OPcache reset for WordPress. Invalidates both in-memory and file-based OPCache upon upgrading WordPress.

== Description ==

This plugin clears OPcache after updating WordPress core, themes, and files.
Unlike other plugins, it is also compatible with [WordPress updates made by Linux cron](https://www.getpagespeed.com/server-setup/performance-friendly-wordpress-updates).

### Features

* Automatic OPcache reset after plugin/theme/core updates
* Clears both memory-based and file-based OPcache
* Works with cron-based WordPress updates (CLI context)
* WP-CLI commands for manual OPcache management
* Zero external dependencies and no shell commands

### Configuration

The plugin works automatically for web-based updates. For CLI-based updates (cron, WP-CLI), configure your PHP-FPM socket:

Create a CacheTool-compatible `.cachetool.yml` in your WordPress root:

    adapter: fastcgi
    fastcgi: /run/php-fpm/www.sock

If WP-CLI or cron use an OPcache file cache of their own (`opcache.file_cache`), updates made in the WordPress admin cannot see it. Name that directory in `wp-config.php` and the plugin clears it on every reset as well:

    define( 'GPS_OPCACHE_RESET_EXTRA_FILE_CACHE', '/home/example/.cache/opcache' );

### WP-CLI Commands

Reset OPcache from the command line:

    wp opcache reset

Show OPcache status and statistics:

    wp opcache status

Output status as JSON:

    wp opcache status --format=json

== Changelog ==

= 2.5.0 =
* Fix stale code after cron and WP-CLI updates on PHP-FPM pools that use `opcache.file_cache`: the pool's file cache is now cleared before its memory is reset
* Fix resets of PHP-FPM pools that run with `opcache.file_cache_only`
* Add the optional `GPS_OPCACHE_RESET_EXTRA_FILE_CACHE` constant to also clear another OPcache file cache, such as the one used by WP-CLI
* Remove only OPcache's own entries from a file cache directory: the directory itself and anything else stored in it are left alone

= 2.4.3 =
* Exclude development tooling files that leaked into the 2.4.2 release package

= 2.4.2 =
* Fix PHP warning `pack(): 1 arguments unused` in the FastCGI BEGIN_REQUEST builder, which made every WP-CLI cron run produce output

= 2.4.1 =
* Reset PHP-FPM OPcache from cron and WP-CLI without `shell_exec` or a CacheTool binary
* Replace shell-based file cache cleanup with native PHP filesystem operations
* Improve FastCGI configuration, response validation, and error handling
* Add direct-access protection and prefix internal functions and constants
* Exclude development-only hidden files from release packages
* Add disabled-`shell_exec` regression coverage

= 2.4.0 =
* Added WP-CLI commands: `wp opcache reset` and `wp opcache status`
* Added direct FastCGI communication (no cachetool dependency required)
* Added support for cachetool.yml configuration format
* Added end-to-end FastCGI testing
* Improved test coverage (34 tests)

= 2.3.0 =
* Added comprehensive Docker-based integration test suite (27 tests)
* Added GitHub Actions CI for linting and testing
* Added PHPStan and PHPCS for code quality
* Improved OPcache reset verification with validate_timestamps=0 testing
* Added pre-commit hooks for automated code checks
* Updated plugin assets (icons, banners)

= 2.2.0 =
* Added support for file-based OPcache clearing with race condition handling
* Improved cachetool invocation with proper PATH handling

= 2.1.2 =
* No calling cachetool opcache:reset for setups with only file cache

= 2.1.0 =
* Handle file OPcaches in a consistent fashion

= 2.0.0 =
* Handle file OPCaches

= 1.0.0 =
* Initial release.
