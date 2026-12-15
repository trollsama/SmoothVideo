// SVP-style vertical split comparison when hardware pre-shader filter (RTX VSR / RTX HDR) is active:
// Left half (x < 0.5): Simulated un-enhanced bilinear baseline (2x2 box downsample)
// Right half (x > 0.5): Full NVIDIA RTX Tensor VSR / HDR output

//!HOOK MAIN
//!BIND HOOKED
//!DESC SmoothVideo SVP Demo Split RTX

vec4 hook() {
    float x = HOOKED_pos.x;
    float line_half_w = max(HOOKED_pt.x * 1.5, 0.0009);

    if (abs(x - 0.5) <= line_half_w) {
        return vec4(0.22, 0.74, 0.97, 1.0);
    }
    if (x < 0.5) {
        vec2 pt = HOOKED_pt * 1.35;
        vec4 b = 0.25 * (
            HOOKED_tex(HOOKED_pos + vec2(-pt.x, -pt.y)) +
            HOOKED_tex(HOOKED_pos + vec2( pt.x, -pt.y)) +
            HOOKED_tex(HOOKED_pos + vec2(-pt.x,  pt.y)) +
            HOOKED_tex(HOOKED_pos + vec2( pt.x,  pt.y))
        );
        return b;
    }
    return HOOKED_tex(HOOKED_pos);
}
