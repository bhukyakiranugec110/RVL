// RVL HDR Grade (GPLv3)
// Grades HDR10 / HDR10+ / HLG pictures in real light (nits), before tone mapping or HDR passthrough.
// Only brightness is moved and the colour is scaled with it, so hues stay put and pure black stays black.

//!PARAM hg_exposure
//!DESC Exposure in stops
//!TYPE DYNAMIC float
//!MINIMUM -2.0
//!MAXIMUM 2.0
0.0

//!PARAM hg_contrast
//!DESC Contrast around mid grey
//!TYPE DYNAMIC float
//!MINIMUM -0.5
//!MAXIMUM 0.5
0.0

//!PARAM hg_shadows
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!PARAM hg_midtones
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!PARAM hg_highlights
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!PARAM hg_saturation
//!TYPE DYNAMIC float
//!MINIMUM -1.0
//!MAXIMUM 1.0
0.0

//!PARAM hg_hlg
//!DESC 0 = PQ source, 1 = HLG source
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.0

//!PARAM hg_peak
//!DESC Brightest level the film was mastered for, in nits
//!TYPE DYNAMIC float
//!MINIMUM 100.0
//!MAXIMUM 10000.0
1000.0

//!HOOK MAIN
//!BIND HOOKED
//!DESC RVL HDR Grade

const vec3 HG_LUMA = vec3(0.2627, 0.6780, 0.0593);

vec3 hg_pq_to_nits(vec3 e) {
    vec3 p = pow(clamp(e, 0.0, 1.0), vec3(1.0 / 78.84375));
    return 10000.0 * pow(max(p - 0.8359375, 0.0) / (18.8515625 - 18.6875 * p), vec3(1.0 / 0.1593017578125));
}

vec3 hg_nits_to_pq(vec3 n) {
    vec3 p = pow(clamp(n / 10000.0, 0.0, 1.0), vec3(0.1593017578125));
    return pow((0.8359375 + 18.8515625 * p) / (1.0 + 18.6875 * p), vec3(78.84375));
}

// HLG is scene light; gamma 1.2 turns it into what a 1000-nit screen shows.
vec3 hg_hlg_to_nits(vec3 e) {
    e = clamp(e, 0.0, 1.0);
    vec3 s = mix(e * e / 3.0, (exp((e - 0.55991073) / 0.17883277) + 0.28466892) / 12.0, step(0.5, e));
    return 1000.0 * s * pow(max(dot(s, HG_LUMA), 1e-9), 0.2);
}

vec3 hg_nits_to_hlg(vec3 n) {
    vec3 d = max(n, 0.0) / 1000.0;
    vec3 s = clamp(d * pow(max(dot(d, HG_LUMA), 1e-9), -0.2 / 1.2), 0.0, 1.0);
    return mix(sqrt(3.0 * s), 0.17883277 * log(max(12.0 * s - 0.28466892, 1e-6)) + 0.55991073, step(1.0 / 12.0, s));
}

vec4 hook() {
    vec4 col = HOOKED_texOff(0);
    vec3 rgb = hg_hlg > 0.5 ? hg_hlg_to_nits(col.rgb) : hg_pq_to_nits(col.rgb);
    float y = dot(rgb, HG_LUMA);
    if (y < 1e-4)
        return col;

    // Stops above or below HDR mid grey (26 nits). Each range is a smooth, overlapping window.
    float s = (log2(y / 26.0) + hg_exposure) * (1.0 + hg_contrast);
    float lo = 1.0 - smoothstep(-5.0, -0.5, s);
    float mid = exp(-s * s / 6.5);
    float hi = smoothstep(1.0, 5.0, s);
    float yn = 26.0 * exp2(s + 1.5 * hg_shadows * lo + hg_midtones * mid + 1.5 * hg_highlights * hi);

    // Roll brightened highlights off smoothly instead of clipping them at the mastering peak.
    float knee = 0.7 * hg_peak, room = 0.3 * hg_peak;
    if (yn > y && yn > knee)
        yn = max(y, knee + room * (1.0 - exp(-(yn - knee) / room)));

    rgb = max(mix(vec3(yn), rgb * (yn / y), 1.0 + hg_saturation), 0.0);
    col.rgb = hg_hlg > 0.5 ? hg_nits_to_hlg(rgb) : hg_nits_to_pq(rgb);
    return col;
}
