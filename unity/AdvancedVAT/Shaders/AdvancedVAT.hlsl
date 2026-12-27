// Advanced VAT decoder. Works in object space: the baker already converted axes and units.
// Every fetch is an integer Load, so texture filtering and wrap modes never matter.
#ifndef ADVANCED_VAT_INCLUDED
#define ADVANCED_VAT_INCLUDED

// Include AdvancedVATDeclare.hlsl first and expand AVAT_TEXTURES and AVAT_PROPERTIES before this file.

float AvatCurrentFrame(float time)
{
    float frame = _AvatFrame;
    if (_AvatAutoPlay > 0.5)
    {
        frame = max(time - _AvatTimeOffset, 0) * _AvatFps * _AvatSpeed;
        if (_AvatLoop > 0.5)
            frame -= floor(frame / _AvatFrames) * _AvatFrames;
    }
    return clamp(frame, 0, _AvatFrames - 1);
}

float3 AvatNormal(uint2 cell, uint frame)
{
    int3 texel = int3(cell.x, cell.y + frame * (uint)_AvatRows, 0);
    float3 normal;
    if (_AvatPackedNormal.x < 2)
    {
        normal = _AvatNormal.Load(texel).xyz * 2 - 1;
    }
    else
    {
        // Octahedral mapping: two steps on a square, joined into one whole number in the position's alpha.
        uint levels = (uint)_AvatPackedNormal.x;
        uint code = (uint)round(_AvatPosition.Load(texel).w * _AvatPackedNormal.y + _AvatPackedNormal.z);
        float2 square = float2(code / levels, code % levels) / (levels - 1) * 2 - 1;
        normal = float3(square, 1 - abs(square.x) - abs(square.y));
        float fold = max(-normal.z, 0);
        normal.xy += float2(normal.x >= 0 ? -fold : fold, normal.y >= 0 ? -fold : fold);
        normal = normalize(normal);
    }
    return normal;
}

float4 AvatPosition(uint2 cell, uint frame)
{
    float4 p = _AvatPosition.Load(int3(cell.x, cell.y + frame * (uint)_AvatRows, 0));
    return float4(lerp(_AvatPosMin.xyz, _AvatPosMax.xyz, p.xyz), p.w);
}

float4 AvatRotation(uint2 cell, uint frame)
{
    float4 q = _AvatRotation.Load(int3(cell.x, cell.y + frame * (uint)_AvatRows, 0));
    return _AvatSignedRotation > 0.5 ? q : q * 2 - 1;
}

float3 AvatRotate(float4 q, float3 v)
{
    return v + 2 * cross(q.xyz, cross(q.xyz, v) + q.w * v);
}

// bones and weights: mesh UV channels 1 to 4, two values each. The rows after the last frame hold the pivots.
void AvatDecodeBones(inout float3 position, inout float3 normal, float4 bones, float4 weights, float frame)
{
    uint a = (uint)floor(frame);
    uint b = min(a + 1, (uint)_AvatFrames - 1);
    float t = _AvatInterpolate > 0.5 ? frac(frame) : 0;
    weights /= max(dot(weights, 1), 1e-5);
    float3 movedPosition = 0, movedNormal = 0;
    for (int i = 0; i < 4; i++)
    {
        if (weights[i] <= 0)
            continue;
        uint bone = (uint)round(bones[i]);
        uint2 cell = uint2(bone % (uint)_AvatWidth, bone / (uint)_AvatWidth);
        float3 pivot = AvatPosition(cell, (uint)_AvatFrames).xyz;
        float4 p = lerp(AvatPosition(cell, a), AvatPosition(cell, b), t);
        float4 q = normalize(lerp(AvatRotation(cell, a), AvatRotation(cell, b), t));
        movedPosition += (p.xyz + AvatRotate(q, position - pivot) * p.w * _AvatScaleMax) * weights[i];
        movedNormal += AvatRotate(q, normal) * weights[i];
    }
    position = movedPosition;
    normal = normalize(movedNormal);
}

// coord: mesh UV channel 1 (integer texel address), pivotXY / pivotZ: channels 2 and 3 (rigid only).
void AvatDecode(inout float3 position, inout float3 normal, float2 coord, float2 pivotXY, float2 pivotZ, float frame)
{
    uint2 cell = (uint2)round(coord);
    uint a = (uint)floor(frame);
    uint b = min(a + 1, (uint)_AvatFrames - 1);
    float t = _AvatInterpolate > 0.5 ? frac(frame) : 0;

#if defined(_AVAT_FLUID)
    // Topology changes per frame, so there is nothing meaningful to interpolate towards.
    uint3 rgb = (uint3)round(_AvatLut.Load(int3(cell.x, cell.y + a * (uint)_AvatLutRows, 0)).rgb * 255);
    uint index = rgb.r | (rgb.g << 8) | (rgb.b << 16);
    cell = uint2(index % (uint)_AvatWidth, index / (uint)_AvatWidth);
    position = AvatPosition(cell, a).xyz;
    if (_AvatUseNormals > 0.5)
        normal = normalize(AvatNormal(cell, a));
#elif defined(_AVAT_RIGID)
    float3 pivot = float3(pivotXY, pivotZ.x);
    float4 p = lerp(AvatPosition(cell, a), AvatPosition(cell, b), t);
    float4 q = normalize(lerp(AvatRotation(cell, a), AvatRotation(cell, b), t));
    position = p.xyz + AvatRotate(q, position - pivot) * p.w * _AvatScaleMax;
    normal = AvatRotate(q, normal);
#elif defined(_AVAT_SOFT)
    position += lerp(AvatPosition(cell, a).xyz, AvatPosition(cell, b).xyz, t);
    if (_AvatUseNormals > 0.5)
        normal = normalize(lerp(AvatNormal(cell, a), AvatNormal(cell, b), t));
#endif
}

#endif
