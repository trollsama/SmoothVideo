// SVP-style vertical Before/After split-screen comparison:
// Left half (x < 0.5): Original un-upscaled source texture (SV_ORIG)
// Right half (x > 0.5): Active GPU Upscaled / Enhanced frame (HOOKED)

//!HOOK MAIN
//!BIND HOOKED
//!BIND SV_ORIG
//!WIDTH HOOKED.w
//!HEIGHT HOOKED.h
//!DESC SmoothVideo SVP Demo Split

vec4 hook() {
    float x = HOOKED_pos.x;
    float line_half_w = max(HOOKED_pt.x * 1.5, 0.0009);

    if (abs(x - 0.5) <= line_half_w) {
        return vec4(0.22, 0.74, 0.97, 1.0);
    }
    if (x < 0.5) {
        return SV_ORIG_tex(HOOKED_pos);
    }
    return HOOKED_tex(HOOKED_pos);
}
