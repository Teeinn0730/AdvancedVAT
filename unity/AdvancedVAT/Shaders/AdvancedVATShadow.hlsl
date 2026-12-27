#ifndef ADVANCED_VAT_SHADOW_INCLUDED
#define ADVANCED_VAT_SHADOW_INCLUDED

// Shadow caster position. Include after URP's Shadows.hlsl.
float3 _LightDirection;
float3 _LightPosition;

float4 AvatShadowPosition(Attributes v)
{
    Deform(v);
    float3 positionWS = TransformObjectToWorld(v.positionOS.xyz);
    float3 normalWS = TransformObjectToWorldNormal(v.normalOS);
#if _CASTING_PUNCTUAL_LIGHT_SHADOW
    float3 direction = normalize(_LightPosition - positionWS);
#else
    float3 direction = _LightDirection;
#endif
    float4 positionCS = TransformWorldToHClip(ApplyShadowBias(positionWS, normalWS, direction));
#if UNITY_REVERSED_Z
    positionCS.z = min(positionCS.z, UNITY_NEAR_CLIP_VALUE);
#else
    positionCS.z = max(positionCS.z, UNITY_NEAR_CLIP_VALUE);
#endif
    return positionCS;
}

#endif
