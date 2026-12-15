// SmoothVideo — Qualcomm Snapdragon Game Super Resolution (SGSR v1) 1440p Mobile Shader
// Single-pass 12-tap edge-directed spatial super-resolution optimized for Snapdragon Adreno
// tile-based mobile GPUs (minimal ALU & bandwidth overhead, anti-ringing edge reconstruction).

//!HOOK MAIN
//!BIND HOOKED
//!DESC SmoothVideo Snapdragon SGSR 1440p
//!WIDTH 2560
//!HEIGHT 2560 MAIN.h * MAIN.w /
//!WHEN MAIN.w 2560 <

float sgsr_fast_lanczos(float base) {
    float y = base - 1.0;
    float y2 = y * y;
    float y_temp = 0.75 * y + y2;
    return y_temp * y2;
}

float sgsr_luma(vec3 c) {
    // Fast Adreno green-dominant perceptual luma
    return c.g * 0.5 + (c.r + c.b) * 0.25;
}

vec4 hook() {
    vec2 pt = HOOKED_pt;
    vec2 coord = HOOKED_pos * HOOKED_size - vec2(0.5);
    vec2 base = floor(coord);
    vec2 f = coord - base;
    vec2 uv = (base + vec2(0.5)) * pt;

    // Inner 2x2 quad
    vec4 c00_4 = HOOKED_tex(uv);
    vec3 c00 = c00_4.rgb;
    vec3 c10 = HOOKED_tex(uv + vec2(pt.x, 0.0)).rgb;
    vec3 c01 = HOOKED_tex(uv + vec2(0.0, pt.y)).rgb;
    vec3 c11 = HOOKED_tex(uv + pt).rgb;

    // Outer 8 cross taps (12 taps total, single pass)
    vec3 cn0 = HOOKED_tex(uv + vec2(0.0, -pt.y)).rgb;
    vec3 cn1 = HOOKED_tex(uv + vec2(pt.x, -pt.y)).rgb;
    vec3 cw0 = HOOKED_tex(uv + vec2(-pt.x, 0.0)).rgb;
    vec3 cw1 = HOOKED_tex(uv + vec2(-pt.x, pt.y)).rgb;
    vec3 ce0 = HOOKED_tex(uv + vec2(2.0 * pt.x, 0.0)).rgb;
    vec3 ce1 = HOOKED_tex(uv + vec2(2.0 * pt.x, pt.y)).rgb;
    vec3 cs0 = HOOKED_tex(uv + vec2(0.0, 2.0 * pt.y)).rgb;
    vec3 cs1 = HOOKED_tex(uv + vec2(pt.x, 2.0 * pt.y)).rgb;

    float l00 = sgsr_luma(c00);
    float l10 = sgsr_luma(c10);
    float l01 = sgsr_luma(c01);
    float l11 = sgsr_luma(c11);

    // Local edge direction & contrast magnitude (SGSR edge detector)
    float gx = (l10 + l11) - (l00 + l01);
    float gy = (l01 + l11) - (l00 + l10);
    float edge_mag = clamp((abs(gx) + abs(gy)) * 3.2, 0.0, 1.0);

    vec2 dir = vec2(gx, gy);
    float dlen2 = dot(dir, dir);
    dir = (dlen2 > 1e-6) ? (dir * inversesqrt(dlen2)) : vec2(1.0, 0.0);

    // Anisotropic kernel scale: elongate along detected edge, sharpen across normal
    vec2 aniso = vec2(1.0 + 0.38 * edge_mag, 1.0 - 0.24 * edge_mag);

    vec3 acc = vec3(0.0);
    float wsum = 0.0;

    #define SGSR_ACC(tap_rgb, ox, oy) { \
        vec2 d = vec2(ox, oy) - f; \
        vec2 rot = vec2(d.x * dir.x + d.y * dir.y, -d.x * dir.y + d.y * dir.x) * aniso; \
        float r2 = min(dot(rot, rot), 2.25); \
        float w = sgsr_fast_lanczos(r2 * 0.4444); \
        acc += (tap_rgb) * w; \
        wsum += w; \
    }

    SGSR_ACC(cn0,  0.0, -1.0)
    SGSR_ACC(cn1,  1.0, -1.0)
    SGSR_ACC(cw0, -1.0,  0.0)
    SGSR_ACC(c00,  0.0,  0.0)
    SGSR_ACC(c10,  1.0,  0.0)
    SGSR_ACC(ce0,  2.0,  0.0)
    SGSR_ACC(cw1, -1.0,  1.0)
    SGSR_ACC(c01,  0.0,  1.0)
    SGSR_ACC(c11,  1.0,  1.0)
    SGSR_ACC(ce1,  2.0,  1.0)
    SGSR_ACC(cs0,  0.0,  2.0)
    SGSR_ACC(cs1,  1.0,  2.0)
    #undef SGSR_ACC

    vec3 min4 = min(min(c00, c10), min(c01, c11));
    vec3 max4 = max(max(c00, c10), max(c01, c11));
    vec3 res = acc / max(wsum, 1e-5);

    // Integrated single-pass edge contrast boost clamped strictly to neighborhood envelope
    vec3 avg4 = 0.25 * (c00 + c10 + c01 + c11);
    res = res + (res - avg4) * (0.22 * edge_mag);
    return vec4(clamp(res, min4, max4), c00_4.a);
}
