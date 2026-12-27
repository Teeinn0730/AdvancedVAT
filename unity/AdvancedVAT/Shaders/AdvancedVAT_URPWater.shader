// Transparent water for Fluid bakes. Property names match "AdvancedVAT/URP Lit", so a baked
// material keeps its data when its shader is switched between the two.
Shader "AdvancedVAT/URP Water"
{
    Properties
    {
        [MainColor] _WaterColor("Water Color", Color) = (0.35, 0.75, 0.88, 1)
        _WaterColorDistance("Color Distance (m)", Float) = 0.3
        _WaterThickness("Max Thickness (m)", Float) = 0.3
        _ScatterColor("Scatter Color", Color) = (0.06, 0.25, 0.32, 1)
        _Smoothness("Smoothness", Range(0, 1)) = 0.95
        [HDR] _EmissionColor("Emission", Color) = (0, 0, 0, 0)
        [ToggleUI] _WaterRefraction("Refraction (needs Opaque Texture)", Float) = 1
        _WaterIOR("Index of Refraction", Range(1, 1.6)) = 1.33
        [ToggleUI] _WaterSceneDepth("Scene Depth (needs Depth Texture)", Float) = 0
        _WaterShadow("Shadow Strength (dithered)", Range(0, 1)) = 0
        [Enum(UnityEngine.Rendering.CullMode)] _Cull("Cull", Float) = 2

        [Header(Playback)]
        [ToggleUI] _AvatAutoPlay("Auto Play", Float) = 1
        [ToggleUI] _AvatLoop("Loop", Float) = 1
        _AvatSpeed("Speed", Float) = 1
        _AvatTimeOffset("Start Time (seconds)", Float) = 0
        _AvatFrame("Frame (Auto Play off)", Float) = 0

        [Header(Baked data set by the importer)]
        [NoScaleOffset] _AvatPosition("Position", 2D) = "black" {}
        [NoScaleOffset] _AvatNormal("Normal", 2D) = "gray" {}
        [NoScaleOffset] _AvatLut("Lookup", 2D) = "black" {}
        _AvatPosMin("Position Min", Vector) = (0, 0, 0, 0)
        _AvatPosMax("Position Max", Vector) = (1, 1, 1, 0)
        [HideInInspector] _AvatPackedNormal("Packed Normal (levels, scale, bias)", Vector) = (0, 0, 0, 0)
        _AvatWidth("Width", Float) = 1
        _AvatRows("Rows Per Frame", Float) = 1
        _AvatLutRows("Lookup Rows Per Frame", Float) = 1
        _AvatFrames("Frames", Float) = 1
        _AvatFps("FPS", Float) = 24
        _AvatUseNormals("Use Normal Texture", Float) = 1
        // Unused by fluid, declared so the material buffer matches and the SRP Batcher accepts it.
        [HideInInspector] _AvatScaleMax("Scale Max", Float) = 1
        [HideInInspector] _AvatSignedRotation("Signed Rotation", Float) = 1
        [HideInInspector] _AvatInterpolate("Interpolate", Float) = 0
    }

    SubShader
    {
        Tags { "RenderPipeline" = "UniversalPipeline" "RenderType" = "Transparent" "Queue" = "Transparent" "IgnoreProjector" = "True" }
        Cull [_Cull]

        HLSLINCLUDE
        #pragma target 4.5
        #define _AVAT_FLUID 1
        #define _SURFACE_TYPE_TRANSPARENT 1
        #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
        #include "AdvancedVATDeclare.hlsl"
        AVAT_TEXTURES

        CBUFFER_START(UnityPerMaterial)
            half4 _WaterColor;
            half4 _ScatterColor;
            half4 _EmissionColor;
            float _WaterColorDistance;
            float _WaterThickness;
            float _WaterIOR;
            half _WaterRefraction;
            half _WaterSceneDepth;
            half _WaterShadow;
            half _Smoothness;
            AVAT_PROPERTIES
        CBUFFER_END

        #include "AdvancedVAT.hlsl"
        #include "AdvancedVATVertex.hlsl"
        ENDHLSL

        // The triangles are unsorted, so lay down depth first and shade only the nearest surface.
        // URP draws SRPDefaultUnlit before the forward pass of the same object.
        Pass
        {
            Name "WaterDepth"
            Tags { "LightMode" = "SRPDefaultUnlit" }
            ZWrite On
            ColorMask 0

            HLSLPROGRAM
            #pragma vertex Vertex
            #pragma fragment Fragment
            #pragma multi_compile_instancing

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                UNITY_VERTEX_OUTPUT_STEREO
            };

            Varyings Vertex(Attributes v)
            {
                Varyings o = (Varyings)0;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                Deform(v);
                o.positionCS = TransformWorldToHClip(TransformObjectToWorld(v.positionOS.xyz));
                return o;
            }

            half4 Fragment(Varyings i) : SV_Target { return 0; }
            ENDHLSL
        }

        Pass
        {
            Name "ForwardLit"
            Tags { "LightMode" = "UniversalForwardOnly" }
            Blend One OneMinusSrcAlpha
            ZWrite Off
            ZTest LEqual

            HLSLPROGRAM
            #pragma vertex Vertex
            #pragma fragment Fragment
            #pragma multi_compile_instancing
            #pragma multi_compile_fog
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE _MAIN_LIGHT_SHADOWS_SCREEN
            #pragma multi_compile _ _ADDITIONAL_LIGHTS_VERTEX _ADDITIONAL_LIGHTS
            #pragma multi_compile_fragment _ _ADDITIONAL_LIGHT_SHADOWS
            #pragma multi_compile_fragment _ _SHADOWS_SOFT
            #pragma multi_compile_fragment _ _REFLECTION_PROBE_BLENDING
            #pragma multi_compile_fragment _ _REFLECTION_PROBE_BOX_PROJECTION
            #pragma multi_compile _ _FORWARD_PLUS _CLUSTER_LIGHT_LOOP
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/DeclareOpaqueTexture.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/DeclareDepthTexture.hlsl"

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 positionWS : TEXCOORD0;
                float3 normalWS : TEXCOORD1;
                half4 fogAndVertexLight : TEXCOORD2;
                UNITY_VERTEX_INPUT_INSTANCE_ID
                UNITY_VERTEX_OUTPUT_STEREO
            };

            Varyings Vertex(Attributes v)
            {
                Varyings o = (Varyings)0;
                UNITY_SETUP_INSTANCE_ID(v);
                UNITY_TRANSFER_INSTANCE_ID(v, o);
                UNITY_INITIALIZE_VERTEX_OUTPUT_STEREO(o);
                Deform(v);
                o.positionWS = TransformObjectToWorld(v.positionOS.xyz);
                o.positionCS = TransformWorldToHClip(o.positionWS);
                o.normalWS = TransformObjectToWorldNormal(v.normalOS);
                o.fogAndVertexLight = half4(ComputeFogFactor(o.positionCS.z), VertexLighting(o.positionWS, o.normalWS));
                return o;
            }

            float3 ScenePosition(float2 uv)
            {
                float depth = SampleSceneDepth(uv);
            #if !UNITY_REVERSED_Z
                depth = lerp(UNITY_NEAR_CLIP_VALUE, 1, depth);
            #endif
                return ComputeWorldSpacePosition(uv, depth, UNITY_MATRIX_I_VP);
            }

            half4 Fragment(Varyings i, FRONT_FACE_TYPE face : FRONT_FACE_SEMANTIC) : SV_Target
            {
                UNITY_SETUP_INSTANCE_ID(i);
                UNITY_SETUP_STEREO_EYE_INDEX_POST_VERTEX(i);

                InputData input = (InputData)0;
                input.positionWS = i.positionWS;
                input.positionCS = i.positionCS;
                input.normalWS = NormalizeNormalPerPixel(i.normalWS) * IS_FRONT_VFACE(face, 1, -1);
                input.viewDirectionWS = GetWorldSpaceNormalizeViewDir(i.positionWS);
                input.shadowCoord = TransformWorldToShadowCoord(i.positionWS);
                input.fogCoord = i.fogAndVertexLight.x;
                input.vertexLighting = i.fogAndVertexLight.yzw;
                input.bakedGI = SampleSH(input.normalWS);
                input.normalizedScreenSpaceUV = GetNormalizedScreenSpaceUV(i.positionCS);
                input.shadowMask = half4(1, 1, 1, 1);

                // Chord through a round blob: thick where it faces the camera, thin at the silhouette.
                float NdotV = saturate(dot(input.normalWS, input.viewDirectionWS));
                float thickness = max(_WaterThickness, 0) * NdotV;
                float2 uv = input.normalizedScreenSpaceUV;
                if (_WaterSceneDepth > 0.5) // water ends where it meets solid geometry
                    thickness = min(thickness, distance(ScenePosition(uv), i.positionWS));

                half3 transmittance = pow(max(_WaterColor.rgb, 0.001), thickness / max(_WaterColorDistance, 0.0001));
                half fresnel = 0.04 + 0.96 * Pow4(1 - NdotV) * _Smoothness;

                half3 scene = 0;
                half alpha;
                if (_WaterRefraction > 0.5)
                {
                    // Follow the refracted ray to the far side and look up what is behind that point.
                    float3 ray = refract(-input.viewDirectionWS, input.normalWS, 1 / max(_WaterIOR, 1));
                    float4 exitPoint = ComputeScreenPos(TransformWorldToHClip(i.positionWS + ray * thickness));
                    float2 bent = saturate(exitPoint.xy / max(exitPoint.w, 0.0001));
                    // Never pull in an object that stands in front of the water.
                    if (_WaterSceneDepth > 0.5 && dot(ScenePosition(bent) - i.positionWS, input.viewDirectionWS) > 0)
                        bent = uv;
                    transmittance *= 1 - fresnel;
                    scene = SampleSceneColor(bent) * transmittance;
                    alpha = 1;
                }
                else
                {
                    // Plain blending carries one opacity for all channels; the tint comes from the scatter color.
                    transmittance = dot(transmittance, 1.0 / 3.0) * (1 - fresnel);
                    alpha = 1 - transmittance.r;
                }

                SurfaceData surface = (SurfaceData)0;
                surface.albedo = _ScatterColor.rgb * (1 - transmittance);
                surface.alpha = 1;
                surface.smoothness = _Smoothness;
                surface.emission = _EmissionColor.rgb;
                surface.occlusion = 1;

                // The scene behind is already fogged, so only the light added here needs fog.
                half3 color = UniversalFragmentPBR(input, surface).rgb;
                color = MixFogColor(color, unity_FogColor.rgb * (1 - transmittance), input.fogCoord);
                return half4(color + scene, alpha);
            }
            ENDHLSL
        }

        Pass
        {
            Name "ShadowCaster"
            Tags { "LightMode" = "ShadowCaster" }
            ZWrite On
            ColorMask 0

            HLSLPROGRAM
            #pragma vertex Vertex
            #pragma fragment Fragment
            #pragma multi_compile_instancing
            #pragma multi_compile_vertex _ _CASTING_PUNCTUAL_LIGHT_SHADOW
            #include "Packages/com.unity.render-pipelines.core/ShaderLibrary/CommonMaterial.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Shadows.hlsl"
            #include "AdvancedVATShadow.hlsl"

            float4 Vertex(Attributes v) : SV_POSITION
            {
                UNITY_SETUP_INSTANCE_ID(v);
                return AvatShadowPosition(v);
            }

            // A shadow map has no partial shadow, so drop texels in a dither pattern; soft shadows blur it.
            half4 Fragment(float4 positionCS : SV_POSITION) : SV_Target
            {
                float noise = frac(52.9829189 * frac(dot(floor(positionCS.xy), float2(0.06711056, 0.00583715))));
                clip(_WaterShadow - noise - 0.0001);
                return 0;
            }
            ENDHLSL
        }
    }

    CustomEditor "AdvancedVAT.AdvancedVATWaterGUI"
}
