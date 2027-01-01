// RVL Frosted Glass (GPLv3)
// Blurs the live picture behind RVL's own glass panels. Windows cannot blur a video surface itself.

//!PARAM fg_count
//!TYPE DYNAMIC float
//!MINIMUM 0.0
//!MAXIMUM 8.0
0.0

//!PARAM fg_blur
//!TYPE DYNAMIC float
//!MINIMUM 4.0
//!MAXIMUM 200.0
30.0

//!PARAM fg0_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg0_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg0_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg0_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg0_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg1_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg1_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg1_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg1_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg1_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg2_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg2_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg2_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg2_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg2_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg3_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg3_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg3_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg3_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg3_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg4_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg4_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg4_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg4_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg4_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg5_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg5_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg5_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg5_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg5_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg6_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg6_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg6_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg6_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg6_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg7_x
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg7_y
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg7_w
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg7_h
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!PARAM fg7_r
//!TYPE DYNAMIC float
//!MINIMUM -100000.0
//!MAXIMUM 100000.0
0.0

//!HOOK OUTPUT
//!BIND HOOKED
//!DESC RVL Frosted Glass

float fg_inside(vec2 p, float i, float x, float y, float w, float h, float r) {
    if (i >= fg_count)
        return 0.0;
    vec2 q = abs(p - vec2(x + 0.5 * w, y + 0.5 * h)) - 0.5 * vec2(w, h) + r;
    return clamp(0.5 - (length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r), 0.0, 1.0);
}

vec4 hook() {
    vec4 col = HOOKED_tex(HOOKED_pos);
    if (fg_count < 0.5)
        return col;
    vec2 p = HOOKED_pos * HOOKED_size;
    float m = 0.0;
    m = max(m, fg_inside(p, 0.0, fg0_x, fg0_y, fg0_w, fg0_h, fg0_r));
    m = max(m, fg_inside(p, 1.0, fg1_x, fg1_y, fg1_w, fg1_h, fg1_r));
    m = max(m, fg_inside(p, 2.0, fg2_x, fg2_y, fg2_w, fg2_h, fg2_r));
    m = max(m, fg_inside(p, 3.0, fg3_x, fg3_y, fg3_w, fg3_h, fg3_r));
    m = max(m, fg_inside(p, 4.0, fg4_x, fg4_y, fg4_w, fg4_h, fg4_r));
    m = max(m, fg_inside(p, 5.0, fg5_x, fg5_y, fg5_w, fg5_h, fg5_r));
    m = max(m, fg_inside(p, 6.0, fg6_x, fg6_y, fg6_w, fg6_h, fg6_r));
    m = max(m, fg_inside(p, 7.0, fg7_x, fg7_y, fg7_w, fg7_h, fg7_r));
    if (m <= 0.0)
        return col;

    // A spiral of samples, turned slightly per pixel: a wide blur with the fine grain of real frosted glass.
    float turn = 6.2831853 * fract(52.9829189 * fract(dot(floor(p), vec2(0.06711056, 0.00583715))));
    vec3 sum = vec3(0.0);
    for (int i = 0; i < 40; i++) {
        float f = (float(i) + 0.5) / 40.0, a = turn + float(i) * 2.3999632;
        sum += HOOKED_tex(HOOKED_pos + vec2(cos(a), sin(a)) * sqrt(f) * fg_blur * HOOKED_pt).rgb;
    }
    col.rgb = mix(col.rgb, sum * (0.74 / 40.0), m);
    return col;
}
