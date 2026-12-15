// SmoothVideo 1440p Real-Time GPU Upscaler (EASU 12-Tap Edge-Adaptive + RCAS Sharpen)
// Runs natively in libmpv (vo=gpu-next / d3d11) with low GPU overhead.

//!HOOK MAIN
//!BIND HOOKED
//!DESC SmoothVideo FSR-EASU 1440p Upscale
//!WIDTH 2560
//!HEIGHT 2560 MAIN.h * MAIN.w /
//!WHEN MAIN.w 2560 <

float sv_luma(vec3 c) {
    return dot(c, vec3(0.2126, 0.7152, 0.0722));
}

float sv_easu_weight(vec2 d, vec2 dir, vec2 len2, float lob, float clp) {
    // Rotate delta along local edge direction
    vec2 r = vec2(
        d.x * dir.x + d.y * dir.y,
        -d.x * dir.y + d.y * dir.x
    );
    r *= len2;
    float d2 = min(dot(r, r), clp);
    // Fast polynomial windowed Lanczos2 approximation (FSR-EASU style)
    float wB = 0.4 * d2 - 1.0;
    float wA = lob * d2 - 1.0;
    wB *= wB;
    wA *= wA;
    wB = 1.5625 * wB - 0.5625;
    return wB * wA;
}

vec4 hook() {
    vec2 src_coord = HOOKED_pos * HOOKED_size - vec2(0.5);
    vec2 base = floor(src_coord);
    vec2 f = src_coord - base;
    vec2 base_uv = (base + vec2(0.5)) * HOOKED_pt;
    vec2 pt = HOOKED_pt;

    // 12-tap neighborhood gather around base texel:
    //        b   c
    //    e   f   g   h
    //    i   j   k   l
    //        n   o
    vec3 cb = HOOKED_tex(base_uv + vec2( 0.0, -1.0) * pt).rgb;
    vec3 cc = HOOKED_tex(base_uv + vec2( 1.0, -1.0) * pt).rgb;
    vec3 ce = HOOKED_tex(base_uv + vec2(-1.0,  0.0) * pt).rgb;
    vec4 cf4 = HOOKED_tex(base_uv + vec2( 0.0,  0.0) * pt);
    vec3 cf = cf4.rgb;
    vec3 cg = HOOKED_tex(base_uv + vec2( 1.0,  0.0) * pt).rgb;
    vec3 ch = HOOKED_tex(base_uv + vec2( 2.0,  0.0) * pt).rgb;
    vec3 ci = HOOKED_tex(base_uv + vec2(-1.0,  1.0) * pt).rgb;
    vec3 cj = HOOKED_tex(base_uv + vec2( 0.0,  1.0) * pt).rgb;
    vec3 ck = HOOKED_tex(base_uv + vec2( 1.0,  1.0) * pt).rgb;
    vec3 cl = HOOKED_tex(base_uv + vec2( 2.0,  1.0) * pt).rgb;
    vec3 cn = HOOKED_tex(base_uv + vec2( 0.0,  2.0) * pt).rgb;
    vec3 co = HOOKED_tex(base_uv + vec2( 1.0,  2.0) * pt).rgb;

    float lb = sv_luma(cb);
    float lc = sv_luma(cc);
    float le = sv_luma(ce);
    float lf = sv_luma(cf);
    float lg = sv_luma(cg);
    float lh = sv_luma(ch);
    float li = sv_luma(ci);
    float lj = sv_luma(cj);
    float lk = sv_luma(ck);
    float ll = sv_luma(cl);
    float ln = sv_luma(cn);
    float lo = sv_luma(co);

    // Bilinearly blend directional gradients from the 4 inner crosses
    vec2 dir = vec2(0.0);
    float len = 0.0;

    // Top-left (f)
    float wf = (1.0 - f.x) * (1.0 - f.y);
    vec2 gf = vec2(lg - le, lj - lb);
    float lf_mag = max(abs(gf.x) + abs(gf.y), 1e-5);
    dir += wf * gf;
    len += wf * clamp(abs(lg - lf) + abs(lf - le) + abs(lj - lf) + abs(lf - lb), 0.0, 1.0) / (lf_mag + 0.05);

    // Top-right (g)
    float wg = f.x * (1.0 - f.y);
    vec2 gg = vec2(lh - lf, lk - lc);
    float lg_mag = max(abs(gg.x) + abs(gg.y), 1e-5);
    dir += wg * gg;
    len += wg * clamp(abs(lh - lg) + abs(lg - lf) + abs(lk - lg) + abs(lg - lc), 0.0, 1.0) / (lg_mag + 0.05);

    // Bottom-left (j)
    float wj = (1.0 - f.x) * f.y;
    vec2 gj = vec2(lk - li, ln - lf);
    float lj_mag = max(abs(gj.x) + abs(gj.y), 1e-5);
    dir += wj * gj;
    len += wj * clamp(abs(lk - lj) + abs(lj - li) + abs(ln - lj) + abs(lj - lf), 0.0, 1.0) / (lj_mag + 0.05);

    // Bottom-right (k)
    float wk = f.x * f.y;
    vec2 gk = vec2(ll - lj, lo - lg);
    float lk_mag = max(abs(gk.x) + abs(gk.y), 1e-5);
    dir += wk * gk;
    len += wk * clamp(abs(ll - lk) + abs(lk - lj) + abs(lo - lk) + abs(lk - lg), 0.0, 1.0) / (lk_mag + 0.05);

    float dir_len2 = dot(dir, dir);
    if (dir_len2 < 1e-6) {
        dir = vec2(1.0, 0.0);
        len = 0.0;
    } else {
        dir *= inversesqrt(dir_len2);
    }

    float edge_strength = clamp(len * 0.5, 0.0, 1.0);
    edge_strength *= edge_strength;

    // Anisotropic stretch along edge tangent, tighter across edge normal
    float stretch = 1.0 + edge_strength * 0.65;
    vec2 len2 = vec2(1.0 + edge_strength * 0.35, 1.0 / stretch);
    float lob = 0.5 - 0.21 * edge_strength;
    float clp = 1.0 / lob;

    vec3 min4 = min(min(cf, cg), min(cj, ck));
    vec3 max4 = max(max(cf, cg), max(cj, ck));

    vec3 acc = vec3(0.0);
    float wsum = 0.0;
    float w;

    w = sv_easu_weight(vec2( 0.0, -1.0) - f, dir, len2, lob, clp); acc += cb * w; wsum += w;
    w = sv_easu_weight(vec2( 1.0, -1.0) - f, dir, len2, lob, clp); acc += cc * w; wsum += w;
    w = sv_easu_weight(vec2(-1.0,  0.0) - f, dir, len2, lob, clp); acc += ce * w; wsum += w;
    w = sv_easu_weight(vec2( 0.0,  0.0) - f, dir, len2, lob, clp); acc += cf * w; wsum += w;
    w = sv_easu_weight(vec2( 1.0,  0.0) - f, dir, len2, lob, clp); acc += cg * w; wsum += w;
    w = sv_easu_weight(vec2( 2.0,  0.0) - f, dir, len2, lob, clp); acc += ch * w; wsum += w;
    w = sv_easu_weight(vec2(-1.0,  1.0) - f, dir, len2, lob, clp); acc += ci * w; wsum += w;
    w = sv_easu_weight(vec2( 0.0,  1.0) - f, dir, len2, lob, clp); acc += cj * w; wsum += w;
    w = sv_easu_weight(vec2( 1.0,  1.0) - f, dir, len2, lob, clp); acc += ck * w; wsum += w;
    w = sv_easu_weight(vec2( 2.0,  1.0) - f, dir, len2, lob, clp); acc += cl * w; wsum += w;
    w = sv_easu_weight(vec2( 0.0,  2.0) - f, dir, len2, lob, clp); acc += cn * w; wsum += w;
    w = sv_easu_weight(vec2( 1.0,  2.0) - f, dir, len2, lob, clp); acc += co * w; wsum += w;

    // Anti-ringing clamp to inner 2x2 quad bounds
    vec3 pix = clamp(acc / max(wsum, 1e-5), min4, max4);
    return vec4(pix, cf4.a);
}

//!HOOK MAIN
//!BIND HOOKED
//!DESC SmoothVideo FSR-RCAS 1440p Sharpen

vec4 hook() {
    vec3 n = HOOKED_texOff(vec2( 0.0, -1.0)).rgb;
    vec3 w = HOOKED_texOff(vec2(-1.0,  0.0)).rgb;
    vec4 m4 = HOOKED_texOff(vec2( 0.0,  0.0));
    vec3 m = m4.rgb;
    vec3 e = HOOKED_texOff(vec2( 1.0,  0.0)).rgb;
    vec3 s = HOOKED_texOff(vec2( 0.0,  1.0)).rgb;

    float ln = dot(n, vec3(0.2126, 0.7152, 0.0722));
    float lw = dot(w, vec3(0.2126, 0.7152, 0.0722));
    float lm = dot(m, vec3(0.2126, 0.7152, 0.0722));
    float le = dot(e, vec3(0.2126, 0.7152, 0.0722));
    float ls = dot(s, vec3(0.2126, 0.7152, 0.0722));

    float mn = min(lm, min(min(ln, ls), min(lw, le)));
    float mx = max(lm, max(max(ln, ls), max(lw, le)));

    // Robust Contrast-Adaptive Sharpening lobe limiter (stops haloing)
    float hit_min = mn / max(4.0 * mx, 1e-5);
    float hit_max = (1.0 - mx) / max(4.0 * mn - 4.0, -4.0);
    float lobe = max(-hit_min, hit_max);
    // Sharpness strength ~0.35 stops below Nyquist ringing
    float weight = max(-0.1875, min(0.0, lobe)) * 0.75;

    vec3 out_rgb = clamp((weight * (n + s + w + e) + m) / (1.0 + 4.0 * weight), 0.0, 1.0);
    return vec4(out_rgb, m4.a);
}
