// RVL Refined GPU Color Correction Shader (GPLv3)
// Multiplicative luma-preserving white balance (keeps pure blacks pure 0.0), RGB gains,
// and black-anchored ratio-preserving Shadows/Highlights with extended HDR headroom.

//!PARAM temp
//!DESC Color Temperature (-1 cool to +1 warm)
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!PARAM tint
//!DESC Tint (-1 green to +1 magenta)
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!PARAM gain_r
//!DESC Red Gain
//!TYPE DYNAMIC float
//!MINIMUM 0.2
//!MAXIMUM 2.0
1.0

//!PARAM gain_g
//!DESC Green Gain
//!TYPE DYNAMIC float
//!MINIMUM 0.2
//!MAXIMUM 2.0
1.0

//!PARAM gain_b
//!DESC Blue Gain
//!TYPE DYNAMIC float
//!MINIMUM 0.2
//!MAXIMUM 2.0
1.0

//!PARAM shadows
//!DESC Shadows Lift/Crush
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!PARAM highlights
//!DESC Highlights Lift/Compress
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!DESC RVL Refined GPU Color Correction
//!HOOK MAIN
//!BIND HOOKED

vec4 hook() {
    vec4 col = HOOKED_texOff(0);
    vec3 rgb = max(col.rgb, vec3(0.0));

    // 1. Luma-preserving multiplicative white balance (pure black 0,0,0 stays pure black)
    if (abs(temp) > 0.004 || abs(tint) > 0.004) {
        vec3 wb = vec3(
            exp2(temp * 0.22 + tint * 0.08),
            exp2(-tint * 0.14),
            exp2(-temp * 0.22 + tint * 0.08)
        );
        float wb_norm = dot(wb, vec3(0.2126, 0.7152, 0.0722));
        rgb *= wb / max(wb_norm, 1e-4);
    }

    // 2. Smooth RGB Gains
    rgb *= vec3(gain_r, gain_g, gain_b);

    // 3. Ratio-preserving Shadows & Highlights (black-anchored, no grey haze, preserves HDR >1.0)
    if (abs(shadows) > 0.004 || abs(highlights) > 0.004) {
        float Y = dot(max(rgb, vec3(0.0)), vec3(0.2126, 0.7152, 0.0722));
        if (Y > 1e-6) {
            float sh_w = smoothstep(0.45, 0.03, clamp(Y, 0.0, 1.0)) * smoothstep(0.0, 0.022, Y);
            float hi_w = smoothstep(0.48, 1.15, Y);
            float mul = max(0.25, 1.0 + shadows * 0.34 * sh_w + highlights * 0.24 * hi_w);
            rgb *= mul;
        }
    }

    col.rgb = max(rgb, vec3(0.0));
    return col;
}
