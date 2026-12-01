<?php
/**
 * Plugin Name: Site Speed & Security Core (Generic MU-Plugin)
 * Description: 通用脱敏版 WordPress 性能与安全优化核心模块（不依赖特定主题，随时可按常量开关）。
 * Version: 1.0.0
 */

if ( ! defined( 'ABSPATH' ) ) {
    exit;
}

/**
 * 1. 清理 WordPress 默认冗余头部输出（减少无意义请求与版本暴露）
 */
add_action( 'init', function () {
    // 关闭前端 Emoji 额外 JS/CSS 加载
    remove_action( 'wp_head', 'print_emoji_detection_script', 7 );
    remove_action( 'wp_print_styles', 'print_emoji_styles' );
    remove_filter( 'the_content_feed', 'wp_staticize_emoji' );
    remove_filter( 'comment_text_rss', 'wp_staticize_emoji' );

    // 清理无用元标签与版本号
    remove_action( 'wp_head', 'wp_generator' );
    remove_action( 'wp_head', 'rsd_link' );
    remove_action( 'wp_head', 'wlwmanifest_link' );
    remove_action( 'wp_head', 'wp_shortlink_wp_head' );
    remove_action( 'wp_head', 'rest_output_link_wp_head' );
    remove_action( 'wp_head', 'wp_oembed_add_discovery_links' );
} );

// 禁用 XML-RPC 接口，防止暴力破解攻击与服务器资源耗尽
add_filter( 'xmlrpc_enabled', '__return_false' );

/**
 * 2. 安全白名单 JS defer 提速
 *    仅对前端非关键脚本加 defer，严格排除 jQuery、WordPress 内核钩子与常见页面构建器，
 *    避免出现 "wp is not defined" 或表单/弹窗失效的回归问题。
 */
add_filter( 'script_loader_tag', function ( $tag, $handle, $src ) {
    if ( is_admin() || is_user_logged_in() ) {
        return $tag;
    }
    if ( strpos( $tag, 'defer' ) !== false || strpos( $tag, 'async' ) !== false ) {
        return $tag;
    }

    // 严禁 defer 的核心依赖句柄关键字
    $protected_keywords = array(
        'jquery',
        'wp-hooks',
        'wp-i18n',
        'wp-polyfill',
        'wp-api-fetch',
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
 * 3. Contact Form 7 按页条件加载
 *    只有当前页面确实包含 [contact-form-7] 短代码时才加载 CF7 的 CSS 与 JS，
 *    让首页、产品页、博客页省掉不必要的脚本开销。
 */
add_action( 'wp_enqueue_scripts', function () {
    if ( is_admin() || ! function_exists( 'wpcf7_enqueue_scripts' ) ) {
        return;
    }
    global $post;
    $has_cf7 = is_a( $post, 'WP_Post' ) && (
        has_shortcode( $post->post_content, 'contact-form-7' )
        || strpos( $post->post_content, 'wpcf7' ) !== false
    );
    if ( ! $has_cf7 ) {
        wp_dequeue_script( 'contact-form-7' );
        wp_dequeue_style( 'contact-form-7' );
    }
}, 99 );

/**
 * 4. 保护首屏 LCP 大图：强制首屏特色图不走 loading="lazy" 且提升下载优先级
 */
add_filter( 'wp_get_attachment_image_attributes', function ( $attr, $attachment, $size ) {
    if ( is_admin() ) {
        return $attr;
    }
    if ( isset( $attr['fetchpriority'] ) && $attr['fetchpriority'] === 'high' ) {
        unset( $attr['loading'] );
    }
    return $attr;
}, 20, 3 );

/**
 * 5. 添加基础安全响应头（兼容 Cloudflare 代理）
 */
add_action( 'send_headers', function () {
    if ( is_admin() || headers_sent() ) {
        return;
    }
    header( 'X-Content-Type-Options: nosniff' );
    header( 'Referrer-Policy: strict-origin-when-cross-origin' );
    header( 'X-Frame-Options: SAMEORIGIN' );
} );
