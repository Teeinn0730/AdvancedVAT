#ifndef ADVANCED_VAT_VERTEX_INCLUDED
#define ADVANCED_VAT_VERTEX_INCLUDED

// URP vertex input shared by the Advanced VAT shaders. Include after AdvancedVAT.hlsl.
struct Attributes
{
    float4 positionOS : POSITION;
    float3 normalOS : NORMAL;
    float2 uv : TEXCOORD0;
    float2 vatCoord : TEXCOORD1;
    float2 vatPivotXY : TEXCOORD2;
    float2 vatPivotZ : TEXCOORD3;
#if defined(_AVAT_BONE)
    float2 vatWeightZW : TEXCOORD4;
#endif
    UNITY_VERTEX_INPUT_INSTANCE_ID
};

void Deform(inout Attributes v)
{
#if defined(_AVAT_BONE)
    AvatDecodeBones(v.positionOS.xyz, v.normalOS, float4(v.vatCoord, v.vatPivotXY), float4(v.vatPivotZ, v.vatWeightZW),
                    AvatCurrentFrame(_Time.y));
#else
    AvatDecode(v.positionOS.xyz, v.normalOS, v.vatCoord, v.vatPivotXY, v.vatPivotZ, AvatCurrentFrame(_Time.y));
#endif
}

#endif
