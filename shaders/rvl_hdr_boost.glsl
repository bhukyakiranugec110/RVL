// RVL Picture Shader (GPLv3): dark-scene lift, highlight boost, contrast recovery, exposure, filmic curve, vibrance.
// Works on the finished picture, for SDR and for real HDR output. Every curve keeps black black and white white.

//!PARAM out_pq
//!DESC 1 when the screen is being sent real HDR (PQ)
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 1.0
0.0

//!PARAM out_peak
//!DESC Brightest level of that HDR screen, in nits
//!TYPE DYNAMIC float
//!MINIMUM 100.0
//!MAXIMUM 10000.0
203.0

//!PARAM room_gamma
//!DESC Dark room
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 0.2
0.0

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

//!PARAM local_contrast
//!DESC Contrast recovery
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 1.0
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

//!HOOK OUTPUT
//!BIND HOOKED
//!SAVE RVL_S0
//!WIDTH OUTPUT.w 8 /
//!HEIGHT OUTPUT.h 8 /
//!COMPONENTS 1
//!WHEN local_contrast 0.004 >
//!DESC RVL surroundings small

// Brightness is handled on one scale for every screen: 0 = black, 1 = normal (SDR) white, above 1 = HDR highlights.
vec3 rvl_in(vec3 c) {
    if (out_pq < 0.5)
        return max(c, vec3(0.0));
    vec3 p = pow(clamp(c, 0.0, 1.0), vec3(1.0 / 78.84375));
    vec3 nits = 10000.0 * pow(max(p - 0.8359375, 0.0) / (18.8515625 - 18.6875 * p), vec3(1.0 / 0.1593017578125));
    return pow(nits / 203.0, vec3(1.0 / 2.2));
}

vec3 rvl_out(vec3 c) {
    if (out_pq < 0.5)
        return c;
    vec3 p = pow(clamp(pow(max(c, 0.0), vec3(2.2)) * 0.0203, 0.0, 1.0), vec3(0.1593017578125));
    return pow((0.8359375 + 18.8515625 * p) / (1.0 + 18.6875 * p), vec3(78.84375));
}

float rvl_luma(vec3 c) {
    return dot(c, out_pq < 0.5 ? vec3(0.2126, 0.7152, 0.0722) : vec3(0.2627, 0.6780, 0.0593));
}

// The brightest level this screen can show on that scale.
float rvl_top() {
    return out_pq < 0.5 ? 1.0 : pow(max(out_peak, 203.0) / 203.0, 1.0 / 2.2);
}

// A smooth hill that is 0 at both ends and 1 at one third of the way.
float rvl_hill(float x) {
    x = clamp(x, 0.0, 1.0);
    return 6.75 * x * (1.0 - x) * (1.0 - x);
}

// The same for highlights, but flat where it meets white, so clouds and bright faces keep their steps.
float rvl_shine(float x) {
    x = clamp(x, 0.0, 1.0);
    return 6.75 * x * x * (1.0 - x);
}

// How much a colour looks like skin, light or dark: by its hue (red to orange) and not too strong.
float rvl_skin(vec3 c, float mx, float mn) {
    float h = (c.g - c.b) / max(c.r - c.b, 1e-4);
    return step(c.b, c.g) * step(c.g, c.r) * smoothstep(0.08, 0.26, h) * (1.0 - smoothstep(0.55, 0.85, h))
        * (1.0 - smoothstep(0.58, 0.78, (mx - mn) / max(mx, 1e-4)));
}

// Brightening must not clip a colour: pull it towards grey just enough to fit, and keep its brightness.
vec3 rvl_fit(vec3 rgb, vec3 before, float top) {
    float mx = max(rgb.r, max(rgb.g, rgb.b));
    float lim = max(top, max(before.r, max(before.g, before.b)));
    float y = min(rvl_luma(rgb), lim);
    return mx > lim && mx > y ? mix(vec3(y), rgb, (lim - y) / (mx - y)) : rgb;
}

vec4 hook() {
    float y = 0.0;
    for (int i = 0; i < 4; i++)
        for (int j = 0; j < 4; j++)
            y += rvl_luma(rvl_in(HOOKED_tex(HOOKED_pos + (2.0 * vec2(i, j) - 3.0) * HOOKED_pt).rgb));
    return vec4(y / 16.0, 0.0, 0.0, 1.0);
}

//!HOOK OUTPUT
//!BIND RVL_S0
//!SAVE RVL_S1
//!WIDTH RVL_S0.w
//!HEIGHT RVL_S0.h
//!COMPONENTS 1
//!WHEN local_contrast 0.004 >
//!DESC RVL surroundings across

vec4 hook() {
    float y = 0.0, w = 0.0;
    for (int i = -6; i <= 6; i++) {
        float g = exp(-float(i * i) / 18.0);
        y += g * RVL_S0_tex(RVL_S0_pos + vec2(float(i), 0.0) * RVL_S0_pt).x;
        w += g;
    }
    return vec4(y / w, 0.0, 0.0, 1.0);
}

//!HOOK OUTPUT
//!BIND RVL_S1
//!SAVE RVL_AREA
//!WIDTH RVL_S1.w
//!HEIGHT RVL_S1.h
//!COMPONENTS 1
//!WHEN local_contrast 0.004 >
//!DESC RVL surroundings down

vec4 hook() {
    float y = 0.0, w = 0.0;
    for (int i = -6; i <= 6; i++) {
        float g = exp(-float(i * i) / 18.0);
        y += g * RVL_S1_tex(RVL_S1_pos + vec2(0.0, float(i)) * RVL_S1_pt).x;
        w += g;
    }
    return vec4(y / w, 0.0, 0.0, 1.0);
}

//!HOOK OUTPUT
//!BIND HOOKED
//!BIND RVL_AREA
//!WHEN local_contrast 0.004 >
//!DESC RVL Picture

#define RVL_LOCAL 1
// Brightness is handled on one scale for every screen: 0 = black, 1 = normal (SDR) white, above 1 = HDR highlights.
vec3 rvl_in(vec3 c) {
    if (out_pq < 0.5)
        return max(c, vec3(0.0));
    vec3 p = pow(clamp(c, 0.0, 1.0), vec3(1.0 / 78.84375));
    vec3 nits = 10000.0 * pow(max(p - 0.8359375, 0.0) / (18.8515625 - 18.6875 * p), vec3(1.0 / 0.1593017578125));
    return pow(nits / 203.0, vec3(1.0 / 2.2));
}

vec3 rvl_out(vec3 c) {
    if (out_pq < 0.5)
        return c;
    vec3 p = pow(clamp(pow(max(c, 0.0), vec3(2.2)) * 0.0203, 0.0, 1.0), vec3(0.1593017578125));
    return pow((0.8359375 + 18.8515625 * p) / (1.0 + 18.6875 * p), vec3(78.84375));
}

float rvl_luma(vec3 c) {
    return dot(c, out_pq < 0.5 ? vec3(0.2126, 0.7152, 0.0722) : vec3(0.2627, 0.6780, 0.0593));
}

// The brightest level this screen can show on that scale.
float rvl_top() {
    return out_pq < 0.5 ? 1.0 : pow(max(out_peak, 203.0) / 203.0, 1.0 / 2.2);
}

// A smooth hill that is 0 at both ends and 1 at one third of the way.
float rvl_hill(float x) {
    x = clamp(x, 0.0, 1.0);
    return 6.75 * x * (1.0 - x) * (1.0 - x);
}

// The same for highlights, but flat where it meets white, so clouds and bright faces keep their steps.
float rvl_shine(float x) {
    x = clamp(x, 0.0, 1.0);
    return 6.75 * x * x * (1.0 - x);
}

// How much a colour looks like skin, light or dark: by its hue (red to orange) and not too strong.
float rvl_skin(vec3 c, float mx, float mn) {
    float h = (c.g - c.b) / max(c.r - c.b, 1e-4);
    return step(c.b, c.g) * step(c.g, c.r) * smoothstep(0.08, 0.26, h) * (1.0 - smoothstep(0.55, 0.85, h))
        * (1.0 - smoothstep(0.58, 0.78, (mx - mn) / max(mx, 1e-4)));
}

// Brightening must not clip a colour: pull it towards grey just enough to fit, and keep its brightness.
vec3 rvl_fit(vec3 rgb, vec3 before, float top) {
    float mx = max(rgb.r, max(rgb.g, rgb.b));
    float lim = max(top, max(before.r, max(before.g, before.b)));
    float y = min(rvl_luma(rgb), lim);
    return mx > lim && mx > y ? mix(vec3(y), rgb, (lim - y) / (mx - y)) : rgb;
}

float rvl_y(vec2 off) {
    return rvl_luma(rvl_in(HOOKED_tex(HOOKED_pos + off * HOOKED_pt).rgb));
}

vec4 hook() {
    vec4 col = HOOKED_tex(HOOKED_pos);
    vec3 src = rvl_in(col.rgb);
    float Y = rvl_luma(src);
    if (Y <= 1e-5)
        return col;
    float top = rvl_top();
    float y = Y;
    float solid = smoothstep(0.0, 0.03, Y); // black bars and noise next to black stay as they are

    // 1. Exposure in real light; white stays white instead of clipping or turning grey
    if (abs(exposure_boost) > 0.004) {
        float e = exp2(exposure_boost), x = pow(y / top, 2.2);
        y = top * pow(e * x / (1.0 + max(e - 1.0, 0.0) * min(x, 1.0)), 1.0 / 2.2);
    }

    if (room_gamma > 0.004)
        y = top * pow(y / top, 1.0 + room_gamma);

    // 2. Dark-scene lift, then highlight boost
    y += hdr_shadow_lift * 0.075 * rvl_hill(y / 0.52) * solid;
    y += hdr_bright_boost * 0.040 * top * rvl_shine((top - y) / (0.50 * top));

#ifdef RVL_LOCAL
    // 3. Contrast recovery: bring out what differs from its surroundings; big edges are left alone, so no halos
    if (local_contrast > 0.004) {
        float d = Y - RVL_AREA_tex(RVL_AREA_pos).x;
        float up = d * local_contrast * 0.85 * exp(-d * d / 0.045) * solid;
        y = max(y + up * (up > 0.0 ? clamp((top - y) / (0.30 * top), 0.0, 1.0) : smoothstep(0.05, 0.40, Y)), 0.0);
    }
#endif

    // 4. Fine detail depth, ignoring grain
    if (adaptive_dr > 0.004) {
        float ws = 1e-4, ls = 0.0;
        for (int i = 0; i < 8; i++) {
            float a = 0.7853982 * float(i);
            float s = rvl_y(vec2(cos(a), sin(a)) * (i % 2 == 0 ? 6.0 : 3.5));
            float w = exp(-(s - Y) * (s - Y) / 0.0196);
            ws += w;
            ls += w * s;
        }
        float avg = ls / ws, d = Y - avg;
        y = max(y * (1.0 + adaptive_dr * 0.10 * (1.0 - smoothstep(0.04, 0.42, avg)) * solid)
                + d * smoothstep(0.010, 0.065, abs(d)) * 0.24 * adaptive_dr * solid, 0.0);
    }

    // 5. Film-like S-curve around mid grey that protects deep shadows and bright skin
    if (filmic_contrast > 0.004 && y < 1.0) {
        float s = y - 0.105 * sin(6.2831853 * y);
        y = mix(y, s, filmic_contrast * 0.85 * smoothstep(0.02, 0.14, y) * (1.0 - 0.35 * smoothstep(0.78, 0.98, y)));
    }

    vec3 rgb = src * (min(y, max(top, Y)) / Y);

    // 6. Vibrance: quiet colours gain most, skin is protected
    if (abs(vibrance) > 0.004) {
        float mx = max(rgb.r, max(rgb.g, rgb.b)), mn = min(rgb.r, min(rgb.g, rgb.b));
        float sat = mx > 1e-5 ? (mx - mn) / mx : 0.0;
        float w = vibrance > 0.0 ? (1.0 - sat) * (1.0 - 0.80 * rvl_skin(rgb, mx, mn)) : 1.0 - 0.5 * sat;
        rgb = max(mix(vec3(rvl_luma(rgb)), rgb, clamp(1.0 + vibrance * w, 0.40, 1.65)), vec3(0.0));
    }

    col.rgb = rvl_out(rvl_fit(rgb, src, top));
    return col;
}

//!HOOK OUTPUT
//!BIND HOOKED
//!WHEN local_contrast 0.004 > !
//!DESC RVL Picture

// Brightness is handled on one scale for every screen: 0 = black, 1 = normal (SDR) white, above 1 = HDR highlights.
vec3 rvl_in(vec3 c) {
    if (out_pq < 0.5)
        return max(c, vec3(0.0));
    vec3 p = pow(clamp(c, 0.0, 1.0), vec3(1.0 / 78.84375));
    vec3 nits = 10000.0 * pow(max(p - 0.8359375, 0.0) / (18.8515625 - 18.6875 * p), vec3(1.0 / 0.1593017578125));
    return pow(nits / 203.0, vec3(1.0 / 2.2));
}

vec3 rvl_out(vec3 c) {
    if (out_pq < 0.5)
        return c;
    vec3 p = pow(clamp(pow(max(c, 0.0), vec3(2.2)) * 0.0203, 0.0, 1.0), vec3(0.1593017578125));
    return pow((0.8359375 + 18.8515625 * p) / (1.0 + 18.6875 * p), vec3(78.84375));
}

float rvl_luma(vec3 c) {
    return dot(c, out_pq < 0.5 ? vec3(0.2126, 0.7152, 0.0722) : vec3(0.2627, 0.6780, 0.0593));
}

// The brightest level this screen can show on that scale.
float rvl_top() {
    return out_pq < 0.5 ? 1.0 : pow(max(out_peak, 203.0) / 203.0, 1.0 / 2.2);
}

// A smooth hill that is 0 at both ends and 1 at one third of the way.
float rvl_hill(float x) {
    x = clamp(x, 0.0, 1.0);
    return 6.75 * x * (1.0 - x) * (1.0 - x);
}

// The same for highlights, but flat where it meets white, so clouds and bright faces keep their steps.
float rvl_shine(float x) {
    x = clamp(x, 0.0, 1.0);
    return 6.75 * x * x * (1.0 - x);
}

// How much a colour looks like skin, light or dark: by its hue (red to orange) and not too strong.
float rvl_skin(vec3 c, float mx, float mn) {
    float h = (c.g - c.b) / max(c.r - c.b, 1e-4);
    return step(c.b, c.g) * step(c.g, c.r) * smoothstep(0.08, 0.26, h) * (1.0 - smoothstep(0.55, 0.85, h))
        * (1.0 - smoothstep(0.58, 0.78, (mx - mn) / max(mx, 1e-4)));
}

// Brightening must not clip a colour: pull it towards grey just enough to fit, and keep its brightness.
vec3 rvl_fit(vec3 rgb, vec3 before, float top) {
    float mx = max(rgb.r, max(rgb.g, rgb.b));
    float lim = max(top, max(before.r, max(before.g, before.b)));
    float y = min(rvl_luma(rgb), lim);
    return mx > lim && mx > y ? mix(vec3(y), rgb, (lim - y) / (mx - y)) : rgb;
}

float rvl_y(vec2 off) {
    return rvl_luma(rvl_in(HOOKED_tex(HOOKED_pos + off * HOOKED_pt).rgb));
}

vec4 hook() {
    vec4 col = HOOKED_tex(HOOKED_pos);
    vec3 src = rvl_in(col.rgb);
    float Y = rvl_luma(src);
    if (Y <= 1e-5)
        return col;
    float top = rvl_top();
    float y = Y;
    float solid = smoothstep(0.0, 0.03, Y); // black bars and noise next to black stay as they are

    // 1. Exposure in real light; white stays white instead of clipping or turning grey
    if (abs(exposure_boost) > 0.004) {
        float e = exp2(exposure_boost), x = pow(y / top, 2.2);
        y = top * pow(e * x / (1.0 + max(e - 1.0, 0.0) * min(x, 1.0)), 1.0 / 2.2);
    }

    if (room_gamma > 0.004)
        y = top * pow(y / top, 1.0 + room_gamma);

    // 2. Dark-scene lift, then highlight boost
    y += hdr_shadow_lift * 0.075 * rvl_hill(y / 0.52) * solid;
    y += hdr_bright_boost * 0.040 * top * rvl_shine((top - y) / (0.50 * top));

#ifdef RVL_LOCAL
    // 3. Contrast recovery: bring out what differs from its surroundings; big edges are left alone, so no halos
    if (local_contrast > 0.004) {
        float d = Y - RVL_AREA_tex(RVL_AREA_pos).x;
        float up = d * local_contrast * 0.85 * exp(-d * d / 0.045) * solid;
        y = max(y + up * (up > 0.0 ? clamp((top - y) / (0.30 * top), 0.0, 1.0) : smoothstep(0.05, 0.40, Y)), 0.0);
    }
#endif

    // 4. Fine detail depth, ignoring grain
    if (adaptive_dr > 0.004) {
        float ws = 1e-4, ls = 0.0;
        for (int i = 0; i < 8; i++) {
            float a = 0.7853982 * float(i);
            float s = rvl_y(vec2(cos(a), sin(a)) * (i % 2 == 0 ? 6.0 : 3.5));
            float w = exp(-(s - Y) * (s - Y) / 0.0196);
            ws += w;
            ls += w * s;
        }
        float avg = ls / ws, d = Y - avg;
        y = max(y * (1.0 + adaptive_dr * 0.10 * (1.0 - smoothstep(0.04, 0.42, avg)) * solid)
                + d * smoothstep(0.010, 0.065, abs(d)) * 0.24 * adaptive_dr * solid, 0.0);
    }

    // 5. Film-like S-curve around mid grey that protects deep shadows and bright skin
    if (filmic_contrast > 0.004 && y < 1.0) {
        float s = y - 0.105 * sin(6.2831853 * y);
        y = mix(y, s, filmic_contrast * 0.85 * smoothstep(0.02, 0.14, y) * (1.0 - 0.35 * smoothstep(0.78, 0.98, y)));
    }

    vec3 rgb = src * (min(y, max(top, Y)) / Y);

    // 6. Vibrance: quiet colours gain most, skin is protected
    if (abs(vibrance) > 0.004) {
        float mx = max(rgb.r, max(rgb.g, rgb.b)), mn = min(rgb.r, min(rgb.g, rgb.b));
        float sat = mx > 1e-5 ? (mx - mn) / mx : 0.0;
        float w = vibrance > 0.0 ? (1.0 - sat) * (1.0 - 0.80 * rvl_skin(rgb, mx, mn)) : 1.0 - 0.5 * sat;
        rgb = max(mix(vec3(rvl_luma(rgb)), rgb, clamp(1.0 + vibrance * w, 0.40, 1.65)), vec3(0.0));
    }

    col.rgb = rvl_out(rvl_fit(rgb, src, top));
    return col;
}
