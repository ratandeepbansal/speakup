#version 440

// The orb's fluid surface. Three theme colours are folded into each other by a few
// rounds of sine warping; `flow` moves the folds, `level` (the voice's loudness over
// a phrase) stirs and brightens them, and `pulse` (each syllable) swells the body.
// Compiled to fluid.frag.qsb with:
//   qsb --glsl "100 es,120,150" -o shaders/fluid.frag.qsb shaders/fluid.frag

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float flow;
    float level;
    float pulse;
    vec4 c1;
    vec4 c2;
    vec4 c3;
};

void main() {
    vec2 uv = (qt_TexCoord0 - 0.5) * 2.0;          // -1..1 across the item
    float r = length(uv);
    vec2 p = uv * 2.15;
    for (int i = 1; i < 5; i++) {
        float f = float(i);
        p += vec2(sin(p.y * f * 0.9 + flow * 0.9 + f),
                  cos(p.x * f * 0.8 - flow * 0.7 + f * 1.7)) * (0.35 + 0.5 * level) / f * 1.6;
    }
    float v = 0.5 + 0.5 * sin(p.x + p.y + flow * 0.4);
    vec3 col = mix(c1.rgb, c2.rgb, v);
    col = mix(col, c3.rgb, smoothstep(0.6, 1.0, 0.5 + 0.5 * sin(p.x * 1.3 - p.y + 1.0)));

    float edge = 0.82 + 0.125 * pulse;              // the body swells with each syllable
    float body = smoothstep(edge, edge - 0.055, r);
    float rim = smoothstep(edge - 0.43, edge, r);   // brighter toward the rim, like a drop
    vec3 c = col * (0.3 + 0.9 * rim) * (0.3 + 0.7 * level);
    fragColor = vec4(min(c, vec3(1.0)) * body, body) * qt_Opacity;
}
