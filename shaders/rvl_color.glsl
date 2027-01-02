// RVL Refined GPU Color Correction Shader (GPLv3)
// White balance, RGB gains, shadows and highlights. It works on the finished picture, so a slider does the same
// thing on SDR video, on HDR video shown on an SDR screen, and on a real HDR screen.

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

//!DESC RVL Colour Correction
//!HOOK OUTPUT
//!BIND HOOKED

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

// Brightening must not clip a colour: pull it towards grey just enough to fit, and keep its brightness.
vec3 rvl_fit(vec3 rgb, vec3 before, float top) {
    float mx = max(rgb.r, max(rgb.g, rgb.b));
    float lim = max(top, max(before.r, max(before.g, before.b)));
    float y = min(rvl_luma(rgb), lim);
    return mx > lim && mx > y ? mix(vec3(y), rgb, (lim - y) / (mx - y)) : rgb;
}

vec4 hook() {
    vec4 col = HOOKED_tex(HOOKED_pos);
    vec3 src = rvl_in(col.rgb);
    vec3 rgb = src;
    float top = rvl_top();

    // 1. White balance that keeps brightness, and keeps pure black pure
    if (abs(temp) > 0.004 || abs(tint) > 0.004) {
        vec3 wb = exp2(vec3(temp * 0.22 + tint * 0.08, -tint * 0.14, -temp * 0.22 + tint * 0.08));
        rgb *= wb / max(rvl_luma(wb), 1e-4);
    }

    // 2. RGB gains
    rgb = min(rgb * vec3(gain_r, gain_g, gain_b), vec3(max(top, max(src.r, max(src.g, src.b)))));
    vec3 tinted = rgb;

    // 3. Shadows and highlights; black stays black and white is never pushed into clipping
    float y = rvl_luma(rgb);
    if ((abs(shadows) > 0.004 || abs(highlights) > 0.004) && y > 1e-5) {
        float n = y + shadows * 0.075 * rvl_hill(y / 0.52) * smoothstep(0.0, 0.03, y);
        n += highlights > 0.0 ? highlights * 0.080 * top * rvl_hill((top - n) / (0.55 * top))
                              : highlights * 0.24 * n * smoothstep(0.48, 1.15, n / top);
        rgb *= max(n, 0.0) / y;
    }

    col.rgb = rvl_out(rvl_fit(rgb, tinted, top));
    return col;
}
