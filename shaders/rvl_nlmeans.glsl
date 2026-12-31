// RVL Refined Edge-Preserving GPU NLMeans Denoiser (GPLv3)
// Calibrated cinema noise floor so compression blocks & grain clear without waxy faces.

//!PARAM nr_strength
//!DESC Denoise strength (0.0 = off, 1.0 = max)
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.0

//!DESC RVL Refined GPU NLMeans Denoise
//!HOOK LUMA
//!BIND HOOKED

vec4 hook() {
    vec4 center = HOOKED_texOff(0);
    if (nr_strength <= 0.001) {
        return center;
    }

    float c0 = center.x;
    float s = clamp(nr_strength, 0.0, 1.0);
    // Calibrated cinema smoothing sigma: clean grain/blocking removal without oil-painting blur
    float h = mix(0.012, 0.068, s);
    float inv_h2 = 1.0 / (h * h);

    // Pre-fetch center cross for fast symmetric patch comparison
    float cxp = HOOKED_texOff(vec2( 1.0,  0.0)).x;
    float cxm = HOOKED_texOff(vec2(-1.0,  0.0)).x;
    float cyp = HOOKED_texOff(vec2( 0.0,  1.0)).x;
    float cym = HOOKED_texOff(vec2( 0.0, -1.0)).x;

    float w_sum = 1.0;
    float val_sum = c0;

    for (int dy = -1; dy <= 1; ++dy) {
        for (int dx = -1; dx <= 1; ++dx) {
            if (dx == 0 && dy == 0) continue;
            vec2 off = vec2(float(dx), float(dy));
            float n0 = HOOKED_texOff(off).x;
            float nxp = HOOKED_texOff(off + vec2( 1.0,  0.0)).x;
            float nxm = HOOKED_texOff(off + vec2(-1.0,  0.0)).x;
            float nyp = HOOKED_texOff(off + vec2( 0.0,  1.0)).x;
            float nym = HOOKED_texOff(off + vec2( 0.0, -1.0)).x;

            float d2 = (c0 - n0) * (c0 - n0) * 1.4
                + 0.25 * (
                    (cxp - nxp) * (cxp - nxp)
                    + (cxm - nxm) * (cxm - nxm)
                    + (cyp - nyp) * (cyp - nyp)
                    + (cym - nym) * (cym - nym)
                );
            float spatial_w = (dx == 0 || dy == 0) ? 1.0 : 0.65;
            float w = spatial_w * exp(-d2 * inv_h2);
            w_sum += w;
            val_sum += w * n0;
        }
    }

    float denoised = val_sum / w_sum;
    // Preserve crisp natural texture by blending gently at low strengths
    float blend = mix(0.45, 0.90, s);
    center.x = mix(c0, denoised, blend);
    return center;
}
