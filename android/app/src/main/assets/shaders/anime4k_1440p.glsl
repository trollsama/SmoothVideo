// SmoothVideo Anime4K-Style 1440p Real-Time Line Reconstruction & Upscaler
// Pass 1: Sobel Gradient Line Thinning & Deblur (eliminates 720p/1080p anime line halos)
// Pass 2: Edge-Directed 1440p (2560w) Line Upsampling + Cel-Fill Bilateral Polish

//!HOOK MAIN
//!BIND HOOKED
//!DESC SmoothVideo Anime4K Line Restore

float a4k_luma(vec3 c) {
    return dot(c, vec3(0.2126, 0.7152, 0.0722));
}

vec4 hook() {
    vec4 c4 = HOOKED_texOff(vec2(0.0, 0.0));
    vec3 mc = c4.rgb;

    vec3 tl = HOOKED_texOff(vec2(-1.0, -1.0)).rgb;
    vec3 tc = HOOKED_texOff(vec2( 0.0, -1.0)).rgb;
    vec3 tr = HOOKED_texOff(vec2( 1.0, -1.0)).rgb;
    vec3 ml = HOOKED_texOff(vec2(-1.0,  0.0)).rgb;
    vec3 mr = HOOKED_texOff(vec2( 1.0,  0.0)).rgb;
    vec3 bl = HOOKED_texOff(vec2(-1.0,  1.0)).rgb;
    vec3 bc = HOOKED_texOff(vec2( 0.0,  1.0)).rgb;
    vec3 br = HOOKED_texOff(vec2( 1.0,  1.0)).rgb;

    float ltl = a4k_luma(tl); float ltc = a4k_luma(tc); float ltr = a4k_luma(tr);
    float lml = a4k_luma(ml); float lmc = a4k_luma(mc); float lmr = a4k_luma(mr);
    float lbl = a4k_luma(bl); float lbc = a4k_luma(bc); float lbr = a4k_luma(br);

    // Sobel gradient normal across ink lines
    float gx = (ltr + 2.0 * lmr + lbr) - (ltl + 2.0 * lml + lbl);
    float gy = (lbl + 2.0 * lbc + lbr) - (ltl + 2.0 * ltc + ltr);
    float gmag = sqrt(gx * gx + gy * gy);

    if (gmag < 0.015) {
        // Flat cel-shaded area: subtle bilateral micro-denoise
        vec3 avg4 = 0.25 * (tc + bc + ml + mr);
        return vec4(mix(mc, avg4, 0.14), c4.a);
    }

    vec2 n = vec2(gx, gy) / gmag;
    vec3 pos_side = HOOKED_tex(HOOKED_pos + n * HOOKED_pt * 0.85).rgb;
    vec3 neg_side = HOOKED_tex(HOOKED_pos - n * HOOKED_pt * 0.85).rgb;
    float lpos = a4k_luma(pos_side);
    float lneg = a4k_luma(neg_side);

    // Push pixel toward whichever side of the edge contour it sits closer to (gradient push)
    float d_pos = abs(lmc - lpos);
    float d_neg = abs(lmc - lneg);
    vec3 target = (d_pos < d_neg) ? pos_side : neg_side;

    vec3 mn = min(mc, min(min(tc, bc), min(ml, mr)));
    vec3 mx = max(mc, max(max(tc, bc), max(ml, mr)));
    float push_strength = clamp(gmag * 0.55, 0.0, 0.48);
    vec3 restored = clamp(mix(mc, target, push_strength), mn, mx);
    return vec4(restored, c4.a);
}

//!HOOK MAIN
//!BIND HOOKED
//!DESC SmoothVideo Anime4K 1440p Upscale
//!WIDTH 2560
//!HEIGHT 2560 MAIN.h * MAIN.w /
//!WHEN MAIN.w 2560 <

float a4k_lum2(vec3 c) {
    return dot(c, vec3(0.2126, 0.7152, 0.0722));
}

vec4 hook() {
    vec2 pt = HOOKED_pt;
    vec4 c4 = HOOKED_tex(HOOKED_pos);
    vec3 c = c4.rgb;

    vec3 n = HOOKED_tex(HOOKED_pos + vec2( 0.0, -0.75) * pt).rgb;
    vec3 s = HOOKED_tex(HOOKED_pos + vec2( 0.0,  0.75) * pt).rgb;
    vec3 w = HOOKED_tex(HOOKED_pos + vec2(-0.75,  0.0) * pt).rgb;
    vec3 e = HOOKED_tex(HOOKED_pos + vec2( 0.75,  0.0) * pt).rgb;

    vec3 nw = HOOKED_tex(HOOKED_pos + vec2(-0.75, -0.75) * pt).rgb;
    vec3 ne = HOOKED_tex(HOOKED_pos + vec2( 0.75, -0.75) * pt).rgb;
    vec3 sw = HOOKED_tex(HOOKED_pos + vec2(-0.75,  0.75) * pt).rgb;
    vec3 se = HOOKED_tex(HOOKED_pos + vec2( 0.75,  0.75) * pt).rgb;

    // Directional edge coherence along cardinal vs diagonal strokes
    float d_hv = abs(a4k_lum2(n) - a4k_lum2(s)) + abs(a4k_lum2(w) - a4k_lum2(e));
    float d_diag1 = abs(a4k_lum2(nw) - a4k_lum2(se));
    float d_diag2 = abs(a4k_lum2(ne) - a4k_lum2(sw));

    vec3 tangent_avg;
    if (d_diag1 < d_diag2 && d_diag1 * 1.6 < d_hv) {
        tangent_avg = 0.5 * (nw + se);
    } else if (d_diag2 < d_diag1 && d_diag2 * 1.6 < d_hv) {
        tangent_avg = 0.5 * (ne + sw);
    } else {
        tangent_avg = 0.25 * (n + s + w + e);
    }

    vec3 mn = min(c, min(min(n, s), min(w, e)));
    vec3 mx = max(c, max(max(n, s), max(w, e)));

    // Crisp anti-ringing unsharp refinement along detected stroke tangent
    vec3 sharpened = c + (c - 0.25 * (n + s + w + e)) * 0.45;
    vec3 blended = mix(sharpened, 0.5 * (c + tangent_avg), 0.25);
    return vec4(clamp(blended, mn, mx), c4.a);
}
