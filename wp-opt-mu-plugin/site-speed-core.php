<?php
/**
 * Plugin Name: Site Speed, SEO & Security Core (Generic MU-Plugin)
 * Description: 通用脱敏版 WordPress 极限提速、GEO/robots.txt 极速短路由与安全加固核心模块。
 * Version: 1.3.0
 */

if ( ! defined( 'ABSPATH' ) ) {
    exit;
}

/**
 * 1. 极速短路由：直接输出优化版 robots.txt（跳过整套主题加载，响应 < 5ms）
 *    规则：放行主流搜索引擎与 2026 AI 检索爬虫，拦截后台/搜索参数/加购参数防止爬虫打爆 CPU。
 *    如需关闭自定义 robots.txt，在 wp-config.php 定义 define('SITE_SPEED_CUSTOM_ROBOTS', false);
 */
add_action( 'init', function () {
    if ( defined( 'SITE_SPEED_CUSTOM_ROBOTS' ) && ! SITE_SPEED_CUSTOM_ROBOTS ) {
        return;
    }
    $uri = isset( $_SERVER['REQUEST_URI'] ) ? strtok( (string) $_SERVER['REQUEST_URI'], '?' ) : '';
    if ( $uri !== '/robots.txt' ) {
        return;
    }

    $raw_home = function_exists( 'get_option' ) ? (string) get_option( 'home' ) : '';
    $home     = rtrim( $raw_home !== '' ? $raw_home : home_url( '/' ), '/' );
    $body = implode( "\n", array(
        '# Managed by Site Speed Core MU-Plugin',
        'User-agent: *',
        'Allow: /',
        'Disallow: /wp-admin/',
        'Allow: /wp-admin/admin-ajax.php',
        'Disallow: /wp-login.php',
        'Disallow: /?s=',
        'Disallow: /search/',
        'Disallow: /*?replytocom=',
        'Disallow: /*?add-to-cart=',
        'Disallow: /*?orderby=',
        '',
        '# 明确放行主流 AI 搜索检索爬虫（保障 GEO / AI 引用可见度）',
        'User-agent: OAI-SearchBot',
        'Allow: /',
        '',
        'User-agent: ChatGPT-User',
        'Allow: /',
        '',
        'User-agent: PerplexityBot',
        'Allow: /',
        '',
        'User-agent: Claude-SearchBot',
        'Allow: /',
        '',
        'User-agent: Claude-User',
        'Allow: /',
        '',
        'Sitemap: ' . $home . '/sitemap_index.xml',
        'Sitemap: ' . $home . '/wp-sitemap.xml',
        '',
    ) );

    status_header( 200 );
    header( 'Content-Type: text/plain; charset=utf-8' );
    header( 'Cache-Control: public, max-age=3600, s-maxage=86400' );
    echo $body;
    exit;
}, 1 );

/**
 * 2. 清理 WordPress 默认冗余头部输出 + 限制 Heartbeat 高频轮询（大幅降低 VPS CPU 占用）
 */
add_action( 'init', function () {
    remove_action( 'wp_head', 'print_emoji_detection_script', 7 );
    remove_action( 'wp_print_styles', 'print_emoji_styles' );
    remove_filter( 'the_content_feed', 'wp_staticize_emoji' );
    remove_filter( 'comment_text_rss', 'wp_staticize_emoji' );

    remove_action( 'wp_head', 'wp_generator' );
    remove_action( 'wp_head', 'rsd_link' );
    remove_action( 'wp_head', 'wlwmanifest_link' );
    remove_action( 'wp_head', 'wp_shortlink_wp_head' );
    remove_action( 'wp_head', 'rest_output_link_wp_head' );
    remove_action( 'wp_head', 'wp_oembed_add_discovery_links' );
} );

// 禁用 XML-RPC，杜绝暴力破解与 DDoS 放大攻击
add_filter( 'xmlrpc_enabled', '__return_false' );

// 前台关闭 Heartbeat，后台降频到 60 秒一次
add_action( 'init', function () {
    if ( ! is_admin() ) {
        wp_deregister_script( 'heartbeat' );
    }
}, 1 );
add_filter( 'heartbeat_settings', function ( $settings ) {
    $settings['interval'] = 60;
    return $settings;
} );

/**
 * 3. 安全白名单 JS defer 提速
 *    仅对前端非关键脚本加 defer，严格排除 jQuery、WP 内核钩子与主流构建器/电商脚本，
 *    彻底杜绝 "wp is not defined" 或表单/轮播/结账失效。
 */
add_filter( 'script_loader_tag', function ( $tag, $handle, $src ) {
    if ( is_admin() || is_user_logged_in() ) {
        return $tag;
    }
    // 若已启用独立整页优化插件（如 EvolutionCache / WP Rocket / LiteSpeed），把 JS 调度权交给它避免重复处理
    if ( defined( 'FEATHERCACHE_VERSION' ) || defined( 'WP_ROCKET_VERSION' ) || defined( 'LSCWP_V' ) ) {
        return $tag;
    }
    if ( strpos( $tag, 'defer' ) !== false || strpos( $tag, 'async' ) !== false ) {
        return $tag;
    }

    $protected_keywords = array(
        'jquery',
        'wp-hooks',
        'wp-i18n',
        'wp-polyfill',
        'wp-api-fetch',
        'wp-interactivity',
        'wp-util',
        'wp-element',
        'underscore',
        'backbone',
        'lodash',
        'react',
        'trp-',
        'translatepress',
        'evot-',
        'evolution-translate',
        'evolutioncache',
        'feathercache',
        'elementor',
        'woocommerce',
        'wc-',
        'stripe',
        'paypal',
        'turnstile',
        'recaptcha',
    );
    foreach ( $protected_keywords as $kw ) {
        if ( stripos( $handle, $kw ) !== false || stripos( (string) $src, $kw ) !== false ) {
            return $tag;
        }
    }

    return str_replace( ' src=', ' defer src=', $tag );
}, 20, 3 );

/**
 * 4. Contact Form 7 按页条件加载（默认保守开启保护，防止页脚/弹窗/Elementor 模板内嵌表单失效）
 *    仅在确认全站没有页脚或全局弹窗表单时，在 wp-config.php 定义 define('SITE_SPEED_DEQUEUE_CF7', true); 开启。
 */
add_action( 'wp_enqueue_scripts', function () {
    if ( is_admin() || ! function_exists( 'wpcf7_enqueue_scripts' ) ) {
        return;
    }
    if ( ! defined( 'SITE_SPEED_DEQUEUE_CF7' ) || ! SITE_SPEED_DEQUEUE_CF7 ) {
        return;
    }
    global $post;
    $has_cf7 = is_a( $post, 'WP_Post' ) && (
        has_shortcode( $post->post_content, 'contact-form-7' )
        || strpos( $post->post_content, 'wpcf7' ) !== false
    );
    $has_cf7 = (bool) apply_filters( 'site_speed_has_cf7', $has_cf7, $post );
    if ( ! $has_cf7 ) {
        wp_dequeue_script( 'contact-form-7' );
        wp_dequeue_style( 'contact-form-7' );
    }
}, 99 );

/**
 * 5. 首屏 LCP 大图保护 + 异步解码
 */
add_filter( 'wp_get_attachment_image_attributes', function ( $attr, $attachment, $size ) {
    if ( is_admin() ) {
        return $attr;
    }
    if ( empty( $attr['decoding'] ) ) {
        $attr['decoding'] = 'async';
    }
    if ( isset( $attr['fetchpriority'] ) && $attr['fetchpriority'] === 'high' ) {
        unset( $attr['loading'] );
    }
    return $attr;
}, 20, 3 );

/**
 * 6. 缓存响应头 + 安全头 + RSS 防收录
 *    对未登录访客的公开 GET/HEAD 页面下发标准缓存头，协助 Cloudflare 提高命中率。
 */
add_action( 'send_headers', function () {
    if ( headers_sent() ) {
        return;
    }
    header( 'X-Content-Type-Options: nosniff' );
    header( 'Referrer-Policy: strict-origin-when-cross-origin' );
    header( 'X-Frame-Options: SAMEORIGIN' );
    header( 'Permissions-Policy: camera=(), microphone=(), geolocation=()' );

    if ( is_feed() ) {
        header( 'X-Robots-Tag: noindex, follow', true );
        return;
    }

    // 若已启用独立整页缓存插件，不覆盖其精确的 Cache-Control / Vary 策略
    if ( defined( 'FEATHERCACHE_VERSION' ) || defined( 'WP_ROCKET_VERSION' ) || defined( 'LSCWP_V' ) ) {
        return;
    }

    // 严禁对 Cron / AJAX / REST / 登录页 / 电商购物车与结账页 / 含会话 Cookie 的请求下发 public 共享缓存头
    if (
        ( defined( 'DOING_CRON' ) && DOING_CRON )
        || ( defined( 'DOING_AJAX' ) && DOING_AJAX )
        || ( defined( 'REST_REQUEST' ) && REST_REQUEST )
    ) {
        return;
    }
    $req_uri = isset( $_SERVER['REQUEST_URI'] ) ? (string) $_SERVER['REQUEST_URI'] : '';
    if ( preg_match( '#^/(?:wp-login\.php|wp-cron\.php|wp-json/|cart/?|checkout/?|my-account/?)#i', $req_uri ) ) {
        return;
    }
    if (
        ( function_exists( 'is_cart' ) && is_cart() )
        || ( function_exists( 'is_checkout' ) && is_checkout() )
        || ( function_exists( 'is_account_page' ) && is_account_page() )
    ) {
        return;
    }
    if ( ! empty( $_COOKIE ) && is_array( $_COOKIE ) ) {
        foreach ( array_keys( $_COOKIE ) as $ck ) {
            if (
                strpos( $ck, 'wordpress_logged_in_' ) === 0
                || strpos( $ck, 'woocommerce_items_in_cart' ) === 0
                || strpos( $ck, 'wp_woocommerce_session_' ) === 0
                || strpos( $ck, 'comment_author_' ) === 0
            ) {
                return;
            }
        }
    }

    if ( ! is_admin() && ! is_user_logged_in() && ! is_search() && ! is_404() ) {
        $method = isset( $_SERVER['REQUEST_METHOD'] ) ? strtoupper( (string) $_SERVER['REQUEST_METHOD'] ) : 'GET';
        if ( in_array( $method, array( 'GET', 'HEAD' ), true ) ) {
            header( 'Cache-Control: public, max-age=600, s-maxage=600, stale-while-revalidate=86400' );
        }
    }
} );

/**
 * 7. 匿名用户枚举防护（阻止扫描器通过 /?author=1 或 /wp-json/wp/v2/users 探测管理员登录名）
 *    已登录管理员/编辑与区块编辑器完全不受影响；如需放开可在 wp-config.php 定义对应常量。
 */
add_action( 'template_redirect', function () {
    if ( defined( 'SITE_SPEED_ALLOW_AUTHOR_QUERY' ) && SITE_SPEED_ALLOW_AUTHOR_QUERY ) {
        return;
    }
    if ( is_admin() || is_user_logged_in() ) {
        return;
    }
    if ( isset( $_GET['author'] ) && preg_match( '/^\d+$/', (string) $_GET['author'] ) ) {
        status_header( 403 );
        header( 'X-Robots-Tag: noindex, nofollow' );
        exit;
    }
}, 1 );

add_filter( 'rest_endpoints', function ( $endpoints ) {
    if ( defined( 'SITE_SPEED_ALLOW_ANON_USERS_REST' ) && SITE_SPEED_ALLOW_ANON_USERS_REST ) {
        return $endpoints;
    }
    if ( ! is_user_logged_in() ) {
        unset( $endpoints['/wp/v2/users'] );
        unset( $endpoints['/wp/v2/users/(?P<id>[\d]+)'] );
    }
    return $endpoints;
} );
