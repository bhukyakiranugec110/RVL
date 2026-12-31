// RVL Unified SDR + HDR Linear-Light Dynamic Range, Toe-Safe Filmic Curve & Skin-Safe Vibrance (GPLv3)
// Operates at the OUTPUT stage with zero-anchored blacks (0.0 stays 0.0), linear-light EV exposure,
// bilateral-weighted local dynamic range (zero grain amplification), toe-safe filmic S-curve,
// and skin-tone-protected vibrance.

//!PARAM hdr_shadow_lift
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 2.0
0.0

//!PARAM hdr_bright_boost
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 2.0
0.0

//!PARAM exposure_boost
//!TYPE DYNAMIC float
//!MINIMUM -0.5
//!MAXIMUM 0.8
0.0

//!PARAM filmic_contrast
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.0

//!PARAM vibrance
//!TYPE DYNAMIC float
//!MINIMUM -0.5
//!MAXIMUM 1.0
0.0

//!PARAM adaptive_dr
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.0

//!DESC RVL Refined Linear-Light DR, Filmic Curve & Skin-Safe Vibrance
//!HOOK OUTPUT
//!BIND HOOKED

float rvl_luma(vec3 c) {
    return dot(max(c, vec3(0.0)), vec3(0.2126, 0.7152, 0.0722));
}

vec4 hook() {
    vec4 col = HOOKED_tex(HOOKED_pos);
    vec3 rgb = max(col.rgb, vec3(0.0));
    float Y = rvl_luma(rgb);
    if (Y <= 1e-6) {
        return col;
    }

    // Preserve pure OLED/letterbox blacks strictly at 0.0
    float black_anchor = smoothstep(0.0, 0.022, Y);
    float y_cur = Y;

    // 1. True linear-light EV exposure with soft C1 highlight shoulder (preserves extended highlights)
    if (abs(exposure_boost) > 0.004) {
        float y_lin = pow(max(y_cur, 0.0), 2.2);
        float ev_mul = mix(1.0, exp2(exposure_boost), black_anchor);
        float y_ev = y_lin * ev_mul;
        if (y_ev > 0.65 && y_cur <= 1.0) {
            float d = y_ev - 0.65;
            y_ev = 0.65 + 0.35 * (d / (d + 0.55));
        }
        y_cur = pow(max(y_ev, 0.0), 1.0 / 2.2);
    }

    // 2. Perceptual HDR dark-scene shadow lift & smooth highlight lift (zero grey haze)
    if (hdr_shadow_lift > 0.004 || hdr_bright_boost > 0.004) {
        float sh_w = smoothstep(0.46, 0.03, y_cur) * smoothstep(0.0, 0.020, y_cur);
        float hi_w = smoothstep(0.38, 0.92, y_cur) * (1.0 - smoothstep(0.95, 1.08, y_cur));
        float hdr_mul = 1.0 + hdr_shadow_lift * 0.30 * sh_w + hdr_bright_boost * 0.16 * hi_w;
        float y_next = y_cur * hdr_mul;
        if (y_next > 0.80 && y_cur <= 1.0) {
            float d = y_next - 0.80;
            y_next = 0.80 + 0.20 * (d / (d + 0.28));
        }
        y_cur = max(y_next, 0.0);
    }

    // 3. Edge-aware bilateral local contrast (enhances real depth without amplifying film grain/blocks)
    if (adaptive_dr > 0.004) {
        vec2 o1 = vec2(HOOKED_pt.x * 2.5, HOOKED_pt.y * 2.5);
        vec2 o2 = vec2(HOOKED_pt.x * 2.5, -HOOKED_pt.y * 2.5);
        vec2 o3 = vec2(HOOKED_pt.x * 6.0, 0.0);
        vec2 o4 = vec2(0.0, HOOKED_pt.y * 6.0);
        float s1 = rvl_luma(HOOKED_tex(HOOKED_pos + o1).rgb);
        float s2 = rvl_luma(HOOKED_tex(HOOKED_pos - o1).rgb);
        float s3 = rvl_luma(HOOKED_tex(HOOKED_pos + o2).rgb);
        float s4 = rvl_luma(HOOKED_tex(HOOKED_pos - o2).rgb);
        float s5 = rvl_luma(HOOKED_tex(HOOKED_pos + o3).rgb);
        float s6 = rvl_luma(HOOKED_tex(HOOKED_pos - o3).rgb);
        float s7 = rvl_luma(HOOKED_tex(HOOKED_pos + o4).rgb);
        float s8 = rvl_luma(HOOKED_tex(HOOKED_pos - o4).rgb);

        float inv_sig2 = 1.0 / (0.14 * 0.14);
        float ws = 0.0001;
        float ls = 0.0;
        float w1 = exp(-(s1 - Y) * (s1 - Y) * inv_sig2); ws += w1; ls += w1 * s1;
        float w2 = exp(-(s2 - Y) * (s2 - Y) * inv_sig2); ws += w2; ls += w2 * s2;
        float w3 = exp(-(s3 - Y) * (s3 - Y) * inv_sig2); ws += w3; ls += w3 * s3;
        float w4 = exp(-(s4 - Y) * (s4 - Y) * inv_sig2); ws += w4; ls += w4 * s4;
        float w5 = exp(-(s5 - Y) * (s5 - Y) * inv_sig2); ws += w5; ls += w5 * s5;
        float w6 = exp(-(s6 - Y) * (s6 - Y) * inv_sig2); ws += w6; ls += w6 * s6;
        float w7 = exp(-(s7 - Y) * (s7 - Y) * inv_sig2); ws += w7; ls += w7 * s7;
        float w8 = exp(-(s8 - Y) * (s8 - Y) * inv_sig2); ws += w8; ls += w8 * s8;
        float lum_avg = ls / ws;

        // Soft deadzone ignores fine noise/grain while enhancing real scene detail
        float detail = y_cur - lum_avg;
        float detail_mask = smoothstep(0.010, 0.065, abs(detail));
        float dim_lift = adaptive_dr * 0.10 * (1.0 - smoothstep(0.04, 0.42, lum_avg)) * black_anchor;
        float micro = detail * detail_mask * (0.24 * adaptive_dr) * black_anchor;
        y_cur = max(y_cur * (1.0 + dim_lift) + micro, 0.0);
    }

    // 4. Toe-safe cinema S-curve centered around mid-grey (deepens contrast without crushing shadows)
    if (filmic_contrast > 0.004 && y_cur <= 1.0) {
        float y_cl = clamp(y_cur, 0.0, 1.0);
        float y_sc = y_cl - 0.105 * sin(6.2831853 * y_cl);
        // Protect deep shadows (<0.12) and delicate skin highlights (>0.82)
        float guard = smoothstep(0.02, 0.14, y_cl) * (1.0 - 0.35 * smoothstep(0.78, 0.98, y_cl));
        y_cur = mix(y_cl, clamp(y_sc, 0.0, 1.0), filmic_contrast * 0.85 * guard);
    }

    // Ratio-preserving luminance scaling (zero hue shift, preserves HDR >1.0 when present)
    rgb = max(rgb * (y_cur / max(Y, 1e-6)), vec3(0.0));

    // 5. Skin-tone-protected Vibrance (lifts skies/foliage/neon while keeping faces natural)
    if (abs(vibrance) > 0.004) {
        float mx = max(rgb.r, max(rgb.g, rgb.b));
        float mn = min(rgb.r, min(rgb.g, rgb.b));
        float sat = (mx > 1e-5) ? ((mx - mn) / mx) : 0.0;
        // Detect warm skin-tone band (R > G > B) smoothly to avoid orange/magenta skin shifts
        float skin_r = smoothstep(0.02, 0.14, rgb.r - rgb.g);
        float skin_g = smoothstep(0.01, 0.12, rgb.g - rgb.b);
        float skin_protect = 1.0 - 0.62 * skin_r * skin_g;
        float vib_w = (vibrance > 0.0) ? ((1.0 - sat) * skin_protect) : (1.0 - 0.5 * sat);
        float luma_out = rvl_luma(rgb);
        rgb = max(mix(vec3(luma_out), rgb, clamp(1.0 + vibrance * vib_w, 0.40, 1.65)), vec3(0.0));
    }

    col.rgb = rgb;
    return col;
}
