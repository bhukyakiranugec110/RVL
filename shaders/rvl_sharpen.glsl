// RVL Contrast-Adaptive Sharpen (AMD FidelityFX CAS-inspired, GPLv3)
// Zero overshoot/ringing via strict 3x3 local bounds and grain-safe deadzone on LUMA plane.

//!PARAM sharpen_amount
//!DESC Sharpen strength (0.0 = off, 2.0 = strong)
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 2.0
0.0

//!DESC RVL Contrast-Adaptive Sharpen (CAS)
//!HOOK LUMA
//!BIND HOOKED

vec4 hook() {
    vec4 center = HOOKED_texOff(0);
    if (sharpen_amount <= 0.001) {
        return center;
    }

    float e = center.x;
    float b = HOOKED_texOff(vec2( 0.0, -1.0)).x;
    float d = HOOKED_texOff(vec2(-1.0,  0.0)).x;
    float f = HOOKED_texOff(vec2( 1.0,  0.0)).x;
    float h = HOOKED_texOff(vec2( 0.0,  1.0)).x;
    float a = HOOKED_texOff(vec2(-1.0, -1.0)).x;
    float c = HOOKED_texOff(vec2( 1.0, -1.0)).x;
    float g = HOOKED_texOff(vec2(-1.0,  1.0)).x;
    float i = HOOKED_texOff(vec2( 1.0,  1.0)).x;

    // Soft min/max combining cross and full 3x3 window prevents corner aliasing & halos
    float mn_cross = min(min(min(d, e), min(f, b)), h);
    float mn_diag  = min(min(a, c), min(g, i));
    float mn = 0.5 * (mn_cross + min(mn_cross, mn_diag));

    float mx_cross = max(max(max(d, e), max(f, b)), h);
    float mx_diag  = max(max(a, c), max(g, i));
    float mx = 0.5 * (mx_cross + max(mx_cross, mx_diag));

    float span = mx - mn;
    if (span <= 0.006) {
        return center;
    }

    // CAS adaptive lobe weight: gentler on already high-contrast edges (no white halos)
    float s = clamp(sharpen_amount * 0.5, 0.0, 1.0);
    float amp = clamp(min(mn, max(0.0, 2.0 - mx)) / max(mx, 1e-4), 0.0, 1.0);
    amp = sqrt(amp);
    float peak = -1.0 / mix(8.0, 5.0, s);
    float w = amp * peak;

    // Grain-safe deadzone so flat noise and subtle skin texture are not amplified
    float grain_guard = smoothstep(0.008, 0.055, span);
    w *= grain_guard;

    float out_luma = (b * w + d * w + f * w + h * w + e) / (1.0 + 4.0 * w);
    center.x = clamp(out_luma, mn_cross, mx_cross);
    return center;
}
