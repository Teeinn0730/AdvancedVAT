#ifndef ADVANCED_VAT_DECLARE_INCLUDED
#define ADVANCED_VAT_DECLARE_INCLUDED

// Put this inside your material constant buffer.
#define AVAT_PROPERTIES \
    float4 _AvatPosMin; \
    float4 _AvatPosMax; \
    float4 _AvatPackedNormal; \
    float _AvatWidth; \
    float _AvatRows; \
    float _AvatLutRows; \
    float _AvatFrames; \
    float _AvatFps; \
    float _AvatScaleMax; \
    float _AvatSignedRotation; \
    float _AvatUseNormals; \
    float _AvatAutoPlay; \
    float _AvatLoop; \
    float _AvatSpeed; \
    float _AvatTimeOffset; \
    float _AvatFrame; \
    float _AvatInterpolate;

#define AVAT_TEXTURES \
    Texture2D<float4> _AvatPosition; \
    Texture2D<float4> _AvatNormal; \
    Texture2D<float4> _AvatRotation; \
    Texture2D<float4> _AvatLut;

#endif
