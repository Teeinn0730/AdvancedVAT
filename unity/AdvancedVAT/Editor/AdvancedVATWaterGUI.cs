using System.Collections.Generic;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

namespace AdvancedVAT
{
    /// <summary>Default inspector plus a warning when URP does not provide the textures the water reads.</summary>
    public class AdvancedVATWaterGUI : ShaderGUI
    {
        public override void OnGUI(MaterialEditor editor, MaterialProperty[] properties)
        {
            if (FindProperty("_WaterRefraction", properties).floatValue > 0.5f && !HasOpaqueTexture())
                Offer("Refraction needs Opaque Texture on the active URP asset.", EnableOpaqueTexture);
            if (FindProperty("_WaterSceneDepth", properties).floatValue > 0.5f && !HasDepthTexture())
                Offer("Scene Depth needs Depth Texture on the active URP asset, copied after opaques on its renderers.",
                      EnableDepthTexture);
            base.OnGUI(editor, properties);
        }

        static void Offer(string message, System.Action fix)
        {
            EditorGUILayout.HelpBox(message, MessageType.Warning);
            if (GUILayout.Button("Enable in URP Asset"))
                fix();
        }

        // Read by serialized name: the package then compiles without an assembly reference to URP.
        static SerializedProperty Find(Object target, string name) =>
            target == null ? null : new SerializedObject(target).FindProperty(name);

        static RenderPipelineAsset Pipeline => GraphicsSettings.currentRenderPipeline;

        static IEnumerable<SerializedProperty> CopyDepthModes()
        {
            SerializedProperty list = Find(Pipeline, "m_RendererDataList");
            for (int i = 0; list != null && i < list.arraySize; i++)
            {
                SerializedProperty mode = Find(list.GetArrayElementAtIndex(i).objectReferenceValue, "m_CopyDepthMode");
                if (mode != null)
                    yield return mode;
            }
        }

        const int AfterOpaques = 0, AfterTransparents = 1;

        public static bool HasOpaqueTexture() => Find(Pipeline, "m_RequireOpaqueTexture")?.boolValue ?? false;

        public static bool HasDepthTexture()
        {
            if (!(Find(Pipeline, "m_RequireDepthTexture")?.boolValue ?? false))
                return false;
            foreach (SerializedProperty mode in CopyDepthModes())
            {
                if (mode.intValue == AfterTransparents)
                    return false;
            }
            return true;
        }

        public static void EnableOpaqueTexture() => Enable("m_RequireOpaqueTexture");

        public static void EnableDepthTexture()
        {
            Enable("m_RequireDepthTexture");
            foreach (SerializedProperty mode in CopyDepthModes())
            {
                if (mode.intValue != AfterTransparents)
                    continue;
                mode.intValue = AfterOpaques;
                mode.serializedObject.ApplyModifiedProperties();
            }
        }

        static void Enable(string name)
        {
            SerializedProperty property = Find(Pipeline, name);
            if (property == null)
                return;
            property.boolValue = true;
            property.serializedObject.ApplyModifiedProperties();
        }
    }
}
