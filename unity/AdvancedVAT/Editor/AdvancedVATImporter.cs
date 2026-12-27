using System;
using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;

namespace AdvancedVAT
{
    /// <summary>
    /// Sets up files baked by the Blender add-on, only when asked: right-click *_avat.json > Advanced VAT.
    /// Textures get data-safe settings, the mesh gets the bounds of the whole animation, and a material and
    /// prefab are created next to the JSON. Nothing is changed at any other time, so settings edited by hand stay.
    /// Do not add OnPreprocessTexture, OnPostprocessModel or similar here: Unity would then run this class for,
    /// and reimport, every texture and model of the project.
    /// </summary>
    public class AdvancedVATImporter : AssetPostprocessor
    {
        const string Suffix = "_avat.json";
        const string LitShader = "AdvancedVAT/URP Lit", LitSuffix = "_VAT";
        const string WaterShader = "AdvancedVAT/URP Water", WaterSuffix = "_VAT_Water";
        const string MeshSuffix = "_VAT_Mesh.asset";

        [Serializable]
        public class Info
        {
            public string name, mode, engine;
            public int frames, width, rows, lutWidth, lutRows, elements, triangles;
            public float fps, scaleMax;
            public bool signedRotation;
            public float[] posMin, posMax, boundsMin, boundsMax, packedNormal;
            public string positionTexture, normalTexture, rotationTexture, lutTexture, mesh;
        }

        static Info Read(string jsonPath)
        {
            var info = JsonUtility.FromJson<Info>(File.ReadAllText(jsonPath));
            return info != null && info.posMin != null && info.posMin.Length == 3 ? info : null;
        }

        /// <summary>Settings for the files this bake names. Files that are already right are left alone.</summary>
        static void ConfigureFiles(Info info, string folder)
        {
            foreach (string file in new[] { info.positionTexture, info.normalTexture, info.rotationTexture, info.lutTexture })
            {
                if (!string.IsNullOrEmpty(file) && AssetImporter.GetAtPath(folder + file) is TextureImporter texture)
                    SaveIfChanged(texture, () => Configure(texture, info, file));
            }
            if (!string.IsNullOrEmpty(info.mesh) && AssetImporter.GetAtPath(folder + info.mesh) is ModelImporter model)
                SaveIfChanged(model, () => Configure(model));
        }

        static void SaveIfChanged(AssetImporter importer, Action change)
        {
            string before = EditorJsonUtility.ToJson(importer);
            change();
            if (EditorJsonUtility.ToJson(importer) != before)
                importer.SaveAndReimport();
        }

        static void Configure(TextureImporter importer, Info info, string file)
        {
            TextureImporterFormat format = TextureImporterFormat.RGBA32;
            if (file == info.positionTexture || file == info.rotationTexture)
            {
                format = file.EndsWith(".png") ? TextureImporterFormat.RGBA64
                    : IsHalf(importer.assetPath) ? TextureImporterFormat.RGBAHalf : TextureImporterFormat.RGBAFloat;
            }
            else if (file == info.lutTexture && info.elements > 0 && info.elements <= 65536)
            {
                format = TextureImporterFormat.RG16; // the third byte of every index is zero
            }

            importer.textureType = TextureImporterType.Default;
            importer.sRGBTexture = false;
            importer.alphaSource = TextureImporterAlphaSource.FromInput;
            importer.alphaIsTransparency = false;
            importer.mipmapEnabled = false;
            importer.npotScale = TextureImporterNPOTScale.None;
            importer.filterMode = FilterMode.Point;
            importer.wrapMode = TextureWrapMode.Clamp;
            TextureImporterPlatformSettings settings = importer.GetDefaultPlatformTextureSettings();
            settings.maxTextureSize = 16384;
            settings.textureCompression = TextureImporterCompression.Uncompressed;
            settings.crunchedCompression = false;
            settings.format = format;
            importer.SetPlatformTextureSettings(settings);
        }

        /// <summary>Pixel type of the first channel: magic, version, "channels", "chlist", size, "X", type.</summary>
        static bool IsHalf(string path)
        {
            byte[] head = new byte[64];
            using (FileStream stream = File.OpenRead(path))
                stream.Read(head, 0, head.Length);
            return BitConverter.ToInt32(head, 8 + 9 + 7 + 4 + 2) == 1;
        }

        static void Configure(ModelImporter importer)
        {
            importer.materialImportMode = ModelImporterMaterialImportMode.None;
            importer.animationType = ModelImporterAnimationType.None;
            importer.importAnimation = false;
            importer.importBlendShapes = false;
            importer.importCameras = false;
            importer.importLights = false;
            importer.meshCompression = ModelImporterMeshCompression.Off;
            importer.importNormals = ModelImporterNormals.Import;
            importer.importTangents = ModelImporterTangents.None;
            importer.generateSecondaryUV = false; // would overwrite the VAT coordinates
            importer.swapUVChannels = false;
            importer.addCollider = false;
        }

        /// <summary>
        /// The mesh to draw. Usually the imported one; when its bounds or triangles do not cover the whole
        /// animation, a corrected copy is kept next to the bake.
        /// </summary>
        static Mesh FindMesh(Info info, string folder)
        {
            string modelPath = folder + info.mesh, copyPath = folder + info.name + MeshSuffix;
            Mesh source = LoadMesh(modelPath);
            if (source == null)
                return null;
            Vector3 min = ToVector(info.boundsMin), max = ToVector(info.boundsMax);
            float tolerance = (max - min).magnitude * 0.002f;
            bool complete = info.mode != "FLUID" || source.GetIndexCount(0) >= info.triangles * 3;
            var copy = AssetDatabase.LoadAssetAtPath<Mesh>(copyPath);
            if (copy == null && complete && (source.bounds.min - min).magnitude < tolerance && (source.bounds.max - max).magnitude < tolerance)
                return source;

            var importer = (ModelImporter)AssetImporter.GetAtPath(modelPath);
            bool readable = importer.isReadable;
            if (!readable)
            {
                importer.isReadable = true;
                importer.SaveAndReimport();
                source = LoadMesh(modelPath);
            }
            Mesh mesh = UnityEngine.Object.Instantiate(source);
            mesh.name = info.name + "_VAT";
            if (!complete)
                RestoreTriangles(mesh, info);
            var bounds = new Bounds();
            bounds.SetMinMax(min, max);
            mesh.bounds = bounds;
            if (copy == null)
            {
                AssetDatabase.CreateAsset(mesh, copyPath);
                copy = mesh;
            }
            else
            {
                // Overwrite in place, so prefabs and scenes keep pointing at it.
                EditorUtility.CopySerialized(mesh, copy);
                UnityEngine.Object.DestroyImmediate(mesh);
            }
            var serialized = new SerializedObject(copy);
            serialized.FindProperty("m_IsReadable").boolValue = readable; // no second copy in memory at run time
            serialized.ApplyModifiedPropertiesWithoutUndo();
            AssetDatabase.SaveAssetIfDirty(copy);
            if (!readable)
            {
                importer.isReadable = false;
                importer.SaveAndReimport();
            }
            return copy;
        }

        static Mesh LoadMesh(string modelPath)
        {
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(modelPath);
            MeshFilter filter = model == null ? null : model.GetComponentInChildren<MeshFilter>();
            return filter == null ? null : filter.sharedMesh;
        }

        /// <summary>
        /// Unity drops triangles whose corners coincide in the FBX. Bakes made before 0.6.1 can contain some,
        /// and since they are real triangles on other frames the fluid would show holes. The shader takes
        /// positions from the textures, so only the lookup coordinates of the missing corners matter.
        /// </summary>
        static void RestoreTriangles(Mesh mesh, Info info)
        {
            var coord = new List<Vector2>();
            mesh.GetUVs(1, coord);
            int[] old = mesh.triangles;
            if (coord.Count != mesh.vertexCount || old.Length == 0 || old.Length >= info.triangles * 3)
                return;
            int Corner(int vertex) => Mathf.RoundToInt(coord[vertex].y) * info.lutWidth + Mathf.RoundToInt(coord[vertex].x);
            var present = new bool[info.triangles];
            foreach (int vertex in old)
                present[Corner(vertex) / 3] = true;
            // The FBX importer may mirror the mesh, which reverses the order of the corners.
            bool reversed = (Corner(old[1]) - Corner(old[0]) + 3) % 3 == 2;

            var vertices = new List<Vector3>(mesh.vertices);
            var normals = new List<Vector3>(mesh.normals);
            var uv = new List<Vector2>(mesh.uv);
            bool hasNormals = normals.Count == vertices.Count, hasUv = uv.Count == vertices.Count;
            var triangles = new List<int>(old);
            Vector3 center = mesh.bounds.center;
            for (int triangle = 0; triangle < info.triangles; triangle++)
            {
                if (present[triangle])
                    continue;
                for (int i = 0; i < 3; i++)
                {
                    int corner = triangle * 3 + (reversed ? 2 - i : i);
                    triangles.Add(vertices.Count);
                    vertices.Add(center);
                    normals.Add(Vector3.up);
                    uv.Add(Vector2.zero);
                    coord.Add(new Vector2(corner % info.lutWidth, corner / info.lutWidth));
                }
            }
            if (vertices.Count > 65535)
                mesh.indexFormat = UnityEngine.Rendering.IndexFormat.UInt32;
            mesh.SetVertices(vertices);
            if (hasNormals) mesh.SetNormals(normals);
            if (hasUv) mesh.SetUVs(0, uv);
            mesh.SetUVs(1, coord);
            mesh.SetTriangles(triangles, 0);
        }

        /// <summary>Only a reminder. New and re-baked files wait for the menu command.</summary>
        static void OnPostprocessAllAssets(string[] imported, string[] deleted, string[] moved, string[] movedFrom)
        {
            foreach (string path in imported)
            {
                if (path.EndsWith(Suffix))
                    Debug.Log($"Advanced VAT: {Path.GetFileName(path)} is new or was baked again. Right-click it > " +
                              "Advanced VAT > Rebuild Material and Prefab to apply it.", AssetDatabase.LoadMainAssetAtPath(path));
            }
        }

        static List<string> SelectedJsons(string mode = null)
        {
            var paths = new List<string>();
            foreach (UnityEngine.Object selected in Selection.objects)
            {
                string path = AssetDatabase.GetAssetPath(selected);
                if (path.EndsWith(Suffix) && (mode == null || Read(path)?.mode == mode))
                    paths.Add(path);
            }
            return paths;
        }

        [MenuItem("Assets/Advanced VAT/Rebuild Material and Prefab", true)]
        static bool CanRebuild() => SelectedJsons().Count > 0;

        [MenuItem("Assets/Advanced VAT/Rebuild Material and Prefab")]
        static void RebuildSelected() => SelectedJsons().ForEach(Rebuild);

        [MenuItem("Assets/Advanced VAT/Create Water Material and Prefab", true)]
        static bool CanCreateWater() => SelectedJsons("FLUID").Count > 0;

        [MenuItem("Assets/Advanced VAT/Create Water Material and Prefab")]
        static void CreateWaterSelected() => SelectedJsons("FLUID").ForEach(CreateWater);

        /// <summary>Adds a transparent water material and prefab next to a Fluid bake.</summary>
        public static void CreateWater(string jsonPath)
        {
            if (Read(jsonPath)?.mode == "FLUID")
                BuildAssets(jsonPath, WaterShader, WaterSuffix);
            else
                Debug.LogWarning($"Advanced VAT: water needs a Fluid bake, {jsonPath} is not one.");
        }

        /// <summary>Applies the texture and model settings once, and creates or updates material and prefab.</summary>
        public static void Rebuild(string jsonPath)
        {
            BuildAssets(jsonPath, LitShader, LitSuffix);
            // Water is opt-in, but once it exists a re-bake has to update its data too.
            string water = jsonPath.Substring(0, jsonPath.Length - Path.GetFileName(jsonPath).Length)
                           + Read(jsonPath)?.name + WaterSuffix + ".mat";
            if (AssetDatabase.LoadAssetAtPath<Material>(water) != null)
                CreateWater(jsonPath);
        }

        static void BuildAssets(string jsonPath, string shaderName, string suffix)
        {
            Info info = Read(jsonPath);
            if (info == null)
                return;
            string folder = Path.GetDirectoryName(jsonPath).Replace('\\', '/') + "/";
            ConfigureFiles(info, folder);
            if (info.engine != "UNITY")
                Debug.LogWarning($"Advanced VAT: {info.name} was baked for {info.engine}. Set Engine to Unity in Blender and bake again.");
            Shader shader = Shader.Find(shaderName);
            if (shader == null)
            {
                Debug.LogWarning($"Advanced VAT: shader '{shaderName}' is missing or not compiled yet. " +
                                 $"Right-click {jsonPath} > Advanced VAT to build the material and prefab.");
                return;
            }
            string materialPath = folder + info.name + suffix + ".mat";
            var material = AssetDatabase.LoadAssetAtPath<Material>(materialPath);
            bool created = material == null;
            if (created)
            {
                material = new Material(shader) { name = info.name + suffix, enableInstancing = true };
                if (shaderName == WaterShader)
                    SetWaterDefaults(material, info);
            }
            // On a re-bake only the baked data changes; colours and playback settings are kept.
            Apply(material, info, folder);
            if (created)
                AssetDatabase.CreateAsset(material, materialPath);
            else
                EditorUtility.SetDirty(material);

            if (string.IsNullOrEmpty(info.mesh))
                return;
            Mesh mesh = FindMesh(info, folder);
            if (mesh == null)
                return;
            string prefabPath = folder + info.name + suffix + ".prefab";
            if (AssetDatabase.LoadAssetAtPath<GameObject>(prefabPath) != null)
            {
                // The prefab may have been changed by hand, so only the mesh is brought up to date.
                GameObject contents = PrefabUtility.LoadPrefabContents(prefabPath);
                if (SetMesh(contents, mesh, folder))
                    PrefabUtility.SaveAsPrefabAsset(contents, prefabPath);
                PrefabUtility.UnloadPrefabContents(contents);
                return;
            }
            var instance = (GameObject)PrefabUtility.InstantiatePrefab(AssetDatabase.LoadAssetAtPath<GameObject>(folder + info.mesh));
            SetMesh(instance, mesh, folder);
            foreach (Renderer renderer in instance.GetComponentsInChildren<Renderer>())
            {
                var materials = new Material[renderer.sharedMaterials.Length];
                Array.Fill(materials, material);
                renderer.sharedMaterials = materials;
            }
            PrefabUtility.SaveAsPrefabAsset(instance, prefabPath);
            UnityEngine.Object.DestroyImmediate(instance);
        }

        /// <summary>Swaps meshes that belong to this bake; anything else in the prefab is the user's.</summary>
        static bool SetMesh(GameObject root, Mesh mesh, string folder)
        {
            bool changed = false;
            foreach (MeshFilter filter in root.GetComponentsInChildren<MeshFilter>(true))
            {
                if (filter.sharedMesh == mesh || (filter.sharedMesh != null &&
                    !AssetDatabase.GetAssetPath(filter.sharedMesh).StartsWith(folder)))
                    continue;
                filter.sharedMesh = mesh;
                changed = true;
            }
            return changed;
        }

        /// <summary>Starts from the size of the bake and from what the active URP asset can provide.</summary>
        static void SetWaterDefaults(Material material, Info info)
        {
            float thickness = (ToVector(info.boundsMax) - ToVector(info.boundsMin)).magnitude * 0.05f;
            material.SetFloat("_WaterThickness", thickness);
            material.SetFloat("_WaterColorDistance", thickness);
            bool opaque = AdvancedVATWaterGUI.HasOpaqueTexture();
            material.SetFloat("_WaterRefraction", opaque ? 1 : 0);
            material.SetFloat("_WaterSceneDepth", AdvancedVATWaterGUI.HasDepthTexture() ? 1 : 0);
            if (!opaque)
                Debug.LogWarning($"Advanced VAT: {material.name} starts without refraction because Opaque Texture is off " +
                                 "in the URP asset. Tick Refraction on the material to get a button that enables it.");
        }

        static void Apply(Material material, Info info, string folder)
        {
            string[] modes = { "FLUID", "RIGID", "SOFT", "BONE" };
            foreach (string mode in modes)
            {
                if (mode == info.mode) material.EnableKeyword("_AVAT_" + mode);
                else material.DisableKeyword("_AVAT_" + mode);
            }
            material.SetFloat("_Avat", Array.IndexOf(modes, info.mode));
            SetTexture(material, "_AvatPosition", folder, info.positionTexture);
            SetTexture(material, "_AvatNormal", folder, info.normalTexture);
            SetTexture(material, "_AvatRotation", folder, info.rotationTexture);
            SetTexture(material, "_AvatLut", folder, info.lutTexture);
            bool packed = info.packedNormal != null && info.packedNormal.Length == 3;
            material.SetVector("_AvatPackedNormal", packed ? ToVector(info.packedNormal) : Vector3.zero);
            material.SetVector("_AvatPosMin", ToVector(info.posMin));
            material.SetVector("_AvatPosMax", ToVector(info.posMax));
            material.SetFloat("_AvatWidth", info.width);
            material.SetFloat("_AvatRows", info.rows);
            material.SetFloat("_AvatLutRows", info.lutRows);
            material.SetFloat("_AvatFrames", info.frames);
            material.SetFloat("_AvatFps", info.fps);
            material.SetFloat("_AvatScaleMax", info.scaleMax);
            material.SetFloat("_AvatSignedRotation", info.signedRotation ? 1 : 0);
            material.SetFloat("_AvatUseNormals", packed || !string.IsNullOrEmpty(info.normalTexture) ? 1 : 0);
        }

        static void SetTexture(Material material, string property, string folder, string file)
        {
            if (!material.HasProperty(property))
                return;
            material.SetTexture(property, string.IsNullOrEmpty(file)
                ? null : AssetDatabase.LoadAssetAtPath<Texture2D>(folder + file));
        }

        static Vector3 ToVector(float[] v) => new Vector3(v[0], v[1], v[2]);
    }
}
