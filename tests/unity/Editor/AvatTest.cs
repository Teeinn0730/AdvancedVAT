// Unity -batchmode -projectPath <project> -executeMethod AvatTest.Run -avatShots <folder>
// Expects Assets/AdvancedVAT (the package), Assets/AvatTest (this folder) and Assets/Baked (test_bake.py output).
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

public static class AvatTest
{
    static int failures;

    static void Check(string label, bool ok, string detail = "")
    {
        Debug.Log($"AVAT [{(ok ? "PASS" : "FAIL")}] {label} {detail}");
        if (!ok) failures++;
    }

    public static void Run()
    {
        try
        {
            SetupPipeline();
            TestShader();
            string[] bakes = Directory.GetFiles("Assets/Baked", "*_avat.json", SearchOption.AllDirectories).Select(p => p.Replace('\\', '/')).ToArray();
            TestNothingAutomatic(bakes);
            TestBystanders();
            foreach (string json in bakes)
                TestAsset(json);
            string[] args = Environment.GetCommandLineArgs();
            int at = Array.IndexOf(args, "-avatShots");
            if (at >= 0)
            {
                Shots(args[at + 1]);
                MatchesUnityLit(args[at + 1]);
                Water(args[at + 1]);
            }
        }
        catch (Exception ex)
        {
            Debug.LogException(ex);
            failures++;
        }
        Debug.Log($"AVAT RESULT {(failures == 0 ? "ALL PASSED" : failures + " FAILED")}");
        EditorApplication.Exit(failures == 0 ? 0 : 1);
    }

    static void SetupPipeline()
    {
        var renderer = ScriptableObject.CreateInstance<UniversalRendererData>();
        AssetDatabase.CreateAsset(renderer, "Assets/AvatRenderer.asset");
        ResourceReloader.ReloadAllNullIn(renderer, UniversalRenderPipelineAsset.packagePath);
        var pipeline = UniversalRenderPipelineAsset.Create(renderer);
        pipeline.shadowDistance = 40;
        AssetDatabase.CreateAsset(pipeline, "Assets/AvatPipeline.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        PlayerSettings.colorSpace = ColorSpace.Linear;
    }

    static void TestShader()
    {
        TestShader("AdvancedVAT/URP Lit", "FLUID", "RIGID", "SOFT", "BONE");
        TestShader("AdvancedVAT/URP Water", "FLUID");
    }

    static void TestShader(string shaderName, params string[] modes)
    {
        Shader shader = Shader.Find(shaderName);
        foreach (string mode in modes)
        {
            var material = new Material(shader);
            material.EnableKeyword("_AVAT_" + mode);
            for (int pass = 0; pass < material.passCount; pass++)
                ShaderUtil.CompilePass(material, pass, true);
        }
        string errors = string.Join("; ", ShaderUtil.GetShaderMessages(shader).Select(m => $"{m.message} ({m.file}:{m.line})"));
        Check($"{shaderName}: every pass compiles without messages", errors == "", errors);
    }

    /// <summary>Dropping bakes into the project changes nothing; the menu command does, once.</summary>
    static void TestNothingAutomatic(string[] bakes)
    {
        string[] fresh = bakes.Where(b => !File.Exists(b.Replace("_avat.json", "_VAT.prefab"))).ToArray();
        string[] made = fresh.SelectMany(b => Directory.GetFiles(Path.GetDirectoryName(b), "*_VAT*")).ToArray();
        Check("import creates nothing by itself", fresh.Length > 0 && made.Length == 0, $"{fresh.Length} new bakes; {string.Join(", ", made)}");
        Check("import leaves texture settings alone", fresh.All(b => Position(b).sRGBTexture && Position(b).mipmapEnabled));
        Selection.objects = bakes.Select(AssetDatabase.LoadMainAssetAtPath).ToArray();
        Check("menu runs on several bakes", EditorApplication.ExecuteMenuItem("Assets/Advanced VAT/Rebuild Material and Prefab") &&
              bakes.All(b => File.Exists(b.Replace("_avat.json", "_VAT.prefab")) && !Position(b).sRGBTexture));

        string json = bakes.First(b => b.EndsWith("/FluidPNG16_avat.json"));
        Position(json).filterMode = FilterMode.Bilinear;
        Position(json).SaveAndReimport();
        AssetDatabase.ImportAsset(json, ImportAssetOptions.ForceUpdate);
        AssetDatabase.ImportAsset(Position(json).assetPath, ImportAssetOptions.ForceUpdate);
        Check("settings edited by hand stay", Position(json).filterMode == FilterMode.Bilinear);
        AdvancedVAT.AdvancedVATImporter.Rebuild(json);
        Check("rebuild restores them", Position(json).filterMode == FilterMode.Point);
    }

    static TextureImporter Position(string json)
    {
        var info = JsonUtility.FromJson<AdvancedVAT.AdvancedVATImporter.Info>(File.ReadAllText(json));
        return (TextureImporter)AssetImporter.GetAtPath(Path.GetDirectoryName(json).Replace('\\', '/') + "/" + info.positionTexture);
    }

    /// <summary>Only files named by the JSON may be touched, even inside the same folder.</summary>
    static void TestBystanders()
    {
        var hooks = typeof(AdvancedVAT.AdvancedVATImporter).GetMethods(System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Static |
            System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.DeclaredOnly)
            .Select(m => m.Name).Where(n => n.StartsWith("OnPre") || (n.StartsWith("OnPost") && n != "OnPostprocessAllAssets")).ToArray();
        Check("importer hooks into no other asset", hooks.Length == 0, string.Join(", ", hooks));
        const string json = "Assets/Baked/FluidPNG16/FluidPNG16_avat.json", other = "Assets/Baked/FluidPNG16/FluidPNG16_position_paint.png";
        File.Copy("Assets/Baked/FluidPNG16/FluidPNG16_position.png", other, true);
        AssetDatabase.ImportAsset(other);
        string before = File.ReadAllText(other + ".meta");
        AdvancedVAT.AdvancedVATImporter.Rebuild(json);
        var settings = (TextureImporter)AssetImporter.GetAtPath(other);
        Check("texture beside a bake keeps its settings", File.ReadAllText(other + ".meta") == before && settings.sRGBTexture && settings.mipmapEnabled);
        // Baked data that was changed by hand is repaired by a rebuild.
        var material = AssetDatabase.LoadAssetAtPath<Material>("Assets/Baked/FluidPNG16/FluidPNG16_VAT.mat");
        material.SetVector("_AvatPackedNormal", new Vector4(255, 65354, 0, 0));
        AdvancedVAT.AdvancedVATImporter.Rebuild(json);
        Check("rebuild repairs baked values", material.GetVector("_AvatPackedNormal") == new Vector4(255, 65535, 0, 0));
        AssetDatabase.DeleteAsset(other);
    }

    static void TestAsset(string json)
    {
        string folder = Path.GetDirectoryName(json).Replace('\\', '/');
        string name = Path.GetFileName(json).Replace("_avat.json", "");
        var info = JsonUtility.FromJson<AdvancedVAT.AdvancedVATImporter.Info>(File.ReadAllText(json));
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>($"{folder}/{name}_VAT.prefab");
        Check($"{name}: importer made a prefab", prefab != null);
        if (prefab == null) return;

        MeshFilter filter = prefab.GetComponentInChildren<MeshFilter>();
        Mesh mesh = filter.sharedMesh;
        Check($"{name}: mesh follows Read/Write of the FBX", mesh.isReadable == ((ModelImporter)AssetImporter.GetAtPath($"{folder}/{info.mesh}")).isReadable, mesh.isReadable.ToString());
        Log(name, mesh);
        if (AssetDatabase.GetAssetPath(mesh).EndsWith(".asset"))
        {
            mesh = Readable(mesh);
        }
        else
        {
            var importer = (ModelImporter)AssetImporter.GetAtPath($"{folder}/{info.mesh}");
            importer.isReadable = true;
            importer.SaveAndReimport();
            mesh = filter.sharedMesh;
        }
        Material material = filter.GetComponent<Renderer>().sharedMaterial;
        Check($"{name}: no hidden rotation or scale", filter.transform.localToWorldMatrix == Matrix4x4.identity);
        Check($"{name}: animation bounds", (mesh.bounds.max - ToVector(info.boundsMax)).magnitude < 1e-3f, mesh.bounds.ToString());
        var position = (Texture2D)material.GetTexture("_AvatPosition");
        Check($"{name}: texture kept its size", position.width == info.width && position.height == info.rows * (info.frames + (info.mode == "BONE" ? 1 : 0)),
              $"{position.width}x{position.height} {position.format}");

        if (info.mode == "FLUID")
        {
            int corners = mesh.uv2.Select(c => Mathf.RoundToInt(c.y) * info.lutWidth + Mathf.RoundToInt(c.x)).Distinct().Count();
            Check($"{name}: no triangle was lost", corners == info.triangles * 3 && mesh.triangles.Length == corners,
                  $"{mesh.triangles.Length / 3} of {info.triangles}");
            var lut = (Texture2D)material.GetTexture("_AvatLut");
            Check($"{name}: slim lookup", lut.format == (info.elements <= 65536 ? TextureFormat.RG16 : TextureFormat.RGBA32)
                  && lut.width == info.lutWidth && lut.height == info.lutRows * info.frames, lut.format.ToString());
        }

        Vector3[] rest = mesh.vertices;
        int[] triangles = mesh.triangles;
        Vector2[] coord = mesh.uv2;
        // The pivots of bones may stand still while the mesh turns around them.
        float extent = Enumerable.Range(0, 3).Max(i => info.mode == "BONE" ? info.boundsMax[i] - info.boundsMin[i] : info.posMax[i] - info.posMin[i]);
        float tolerance = extent / (position.format == TextureFormat.RGBAHalf ? 1500f
            : position.format == TextureFormat.RGBA64 ? 15000f : 100000f);
        using var reader = new BinaryReader(File.OpenRead($"{folder}/{name}_truth.bytes"));
        int frames = reader.ReadInt32();
        for (int k = 0; k < frames; k++)
        {
            int frame = reader.ReadInt32();
            var truth = new Vector3[reader.ReadInt32()];
            for (int i = 0; i < truth.Length; i++)
                truth[i] = new Vector3(reader.ReadSingle(), reader.ReadSingle(), reader.ReadSingle());
            var truthNormals = new Vector3[reader.ReadInt32()];
            for (int i = 0; i < truthNormals.Length; i++)
                truthNormals[i] = new Vector3(reader.ReadSingle(), reader.ReadSingle(), reader.ReadSingle());
            Decode(mesh, material, info.mode, frame, out Vector3[] p, out Vector3[] n);

            float worst = 0;
            if (info.mode == "FLUID")
            {
                var byCorner = new Vector3[info.triangles * 3];
                for (int i = 0; i < p.Length; i++)
                {
                    int corner = Mathf.RoundToInt(coord[i].y) * info.lutWidth + Mathf.RoundToInt(coord[i].x);
                    byCorner[corner] = p[i];
                    if (corner < truth.Length)
                        worst = Mathf.Max(worst, (p[i] - truth[corner]).magnitude);
                }
                float worstNormal = 0;
                for (int i = 0; i < p.Length; i++)
                {
                    int corner = Mathf.RoundToInt(coord[i].y) * info.lutWidth + Mathf.RoundToInt(coord[i].x);
                    if (corner < truthNormals.Length)
                        worstNormal = Mathf.Max(worstNormal, (n[i] - truthNormals[corner]).magnitude);
                }
                bool coarse = info.packedNormal != null && info.packedNormal.Length == 3 && info.packedNormal[0] < 100;
                Check($"{name} f{frame}: normals match Blender", worstNormal < (coarse ? 0.047f : 0.012f), $"max error {worstNormal:F4}");
                bool collapsed = true;
                for (int i = truth.Length; i < byCorner.Length; i += 3)
                    collapsed &= byCorner[i] == byCorner[i + 1] && byCorner[i] == byCorner[i + 2];
                Check($"{name} f{frame}: unused triangles collapse", collapsed, $"{(byCorner.Length - truth.Length) / 3} unused");
            }
            else
            {
                worst = Mathf.Max(Farthest(p, truth), Farthest(truth, p));
            }
            Check($"{name} f{frame}: positions match Blender", worst < tolerance * 1.8f, $"max error {worst:F6} of {extent:F2}");

            // Outward facing: Unity's clockwise front faces must agree with the decoded normals.
            int agree = 0, total = 0;
            for (int i = 0; i < triangles.Length; i += 3)
            {
                Vector3 a = p[triangles[i]], face = Vector3.Cross(p[triangles[i + 1]] - a, p[triangles[i + 2]] - a);
                if (face.magnitude < tolerance * tolerance * 4) continue;
                total++;
                if (Vector3.Dot(face, n[triangles[i]] + n[triangles[i + 1]] + n[triangles[i + 2]]) > 0) agree++;
            }
            if (total > 0)
                Check($"{name} f{frame}: winding and normals", agree > total * 0.98f, $"{agree}/{total}");
        }
    }

    static void Log(string name, Mesh mesh) => Debug.Log($"AVAT mesh of {name}: {AssetDatabase.GetAssetPath(mesh)}");

    static Mesh Readable(Mesh mesh)
    {
        var serialized = new SerializedObject(mesh);
        serialized.FindProperty("m_IsReadable").boolValue = true;
        serialized.ApplyModifiedPropertiesWithoutUndo();
        return mesh;
    }

    static float Farthest(Vector3[] from, Vector3[] to)
    {
        float worst = 0;
        foreach (Vector3 a in from)
        {
            float best = float.MaxValue;
            foreach (Vector3 b in to)
                best = Mathf.Min(best, (a - b).sqrMagnitude);
            worst = Mathf.Max(worst, best);
        }
        return Mathf.Sqrt(worst);
    }

    static void Decode(Mesh mesh, Material material, string mode, int frame, out Vector3[] p, out Vector3[] n)
    {
        var shader = AssetDatabase.LoadAssetAtPath<ComputeShader>("Assets/AvatTest/Editor/AvatDecodeTest.compute");
        foreach (string m in new[] { "FLUID", "RIGID", "SOFT", "BONE" })
        {
            if (m == mode) shader.EnableKeyword("_AVAT_" + m);
            else shader.DisableKeyword("_AVAT_" + m);
        }
        foreach (string t in new[] { "_AvatPosition", "_AvatNormal", "_AvatRotation", "_AvatLut" })
            shader.SetTexture(0, t, material.GetTexture(t) ?? Texture2D.blackTexture);
        shader.SetVector("_AvatPosMin", material.GetVector("_AvatPosMin"));
        shader.SetVector("_AvatPosMax", material.GetVector("_AvatPosMax"));
        shader.SetVector("_AvatPackedNormal", material.GetVector("_AvatPackedNormal"));
        foreach (string f in new[] { "Width", "Rows", "LutRows", "Frames", "Fps", "ScaleMax", "SignedRotation", "UseNormals", "Interpolate" })
            shader.SetFloat("_Avat" + f, material.GetFloat("_Avat" + f));
        shader.SetFloat("_AvatAutoPlay", 0);
        shader.SetFloat("_AvatFrame", frame);

        int count = mesh.vertexCount;
        var buffers = new List<ComputeBuffer>();
        ComputeBuffer Bind<T>(string id, T[] data, int stride) where T : struct
        {
            var buffer = new ComputeBuffer(count, stride);
            buffer.SetData(data != null && data.Length == count ? data : new T[count]);
            shader.SetBuffer(0, id, buffer);
            buffers.Add(buffer);
            return buffer;
        }
        Bind("_Positions", mesh.vertices, 12);
        Bind("_Normals", mesh.normals, 12);
        Bind("_Coord", mesh.uv2, 8);
        Bind("_PivotXY", mesh.uv3, 8);
        Bind("_PivotZ", mesh.uv4, 8);
        Bind("_WeightZW", mesh.uv5, 8);
        ComputeBuffer outP = Bind("_OutPositions", new Vector3[count], 12), outN = Bind("_OutNormals", new Vector3[count], 12);
        shader.SetInt("_Count", count);
        shader.Dispatch(0, 1024, count / (64 * 1024) + 1, 1);
        p = new Vector3[count];
        n = new Vector3[count];
        outP.GetData(p);
        outN.GetData(n);
        buffers.ForEach(b => b.Dispose());
    }

    static void Shots(string folder)
    {
        Directory.CreateDirectory(folder);
        ShaderUtil.allowAsyncCompilation = false;
        var light = new GameObject("Sun").AddComponent<Light>();
        light.type = LightType.Directional;
        light.intensity = 1.6f;
        light.shadows = LightShadows.Soft;
        light.transform.rotation = Quaternion.Euler(45, -40, 0);
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(0.35f, 0.4f, 0.5f);
        var ground = GameObject.CreatePrimitive(PrimitiveType.Plane);
        ground.transform.localScale = Vector3.one * 5;
        ground.GetComponent<Renderer>().sharedMaterial = new Material(Shader.Find("Universal Render Pipeline/Lit"));
        var camera = new GameObject("Camera").AddComponent<Camera>();
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(0.12f, 0.14f, 0.18f);
        camera.fieldOfView = 40;
        var target = new RenderTexture(640, 480, 24, RenderTextureFormat.ARGB32, RenderTextureReadWrite.sRGB);
        camera.targetTexture = target;

        foreach (string name in new[] { "FluidParticles", "FluidMantaflow", "RigidUnity", "BoneArmature" })
        {
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>($"Assets/Baked/{name}/{name}_VAT.prefab");
            if (prefab == null) continue;
            GameObject instance = UnityEngine.Object.Instantiate(prefab);
            Renderer renderer = instance.GetComponentInChildren<Renderer>();
            var material = new Material(renderer.sharedMaterial);
            renderer.sharedMaterial = material;
            material.SetColor("_BaseColor", name.StartsWith("Fluid") ? new Color(0.1f, 0.4f, 0.85f) : new Color(0.85f, 0.5f, 0.25f));
            material.SetFloat("_AvatAutoPlay", 0);
            Bounds bounds = renderer.bounds;
            ground.transform.position = new Vector3(0, bounds.min.y - 0.01f, 0);
            Vector3 view = new Vector3(0.6f, 0.45f, -1).normalized;
            camera.transform.position = bounds.center + view * bounds.extents.magnitude * 2.6f;
            camera.transform.LookAt(bounds.center);
            foreach (int frame in new[] { 0, 8, 17, 23 })
            {
                material.SetFloat("_AvatFrame", frame);
                camera.Render(); // the first draw after a variant compiles can be incomplete in the editor
                camera.Render();
                RenderTexture.active = target;
                var image = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
                image.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
                int coloured = image.GetPixels().Count(c => Mathf.Max(c.r, c.b) - Mathf.Min(c.r, c.b) > 0.25f);
                bool empty = name == "FluidParticles" ? frame == 0 : name == "FluidMantaflow" && frame == 23;
                Check($"{name} f{frame}: rendered", empty ? coloured == 0 : coloured > 1000, $"{coloured} pixels");
                File.WriteAllBytes($"{folder}/{name}_{frame:D2}.png", image.EncodeToPNG());
            }
            UnityEngine.Object.DestroyImmediate(instance);
        }
    }

    static Color[] Render(Camera camera, string file = null)
    {
        camera.Render(); // the first draw after a variant compiles can be incomplete in the editor
        camera.Render();
        RenderTexture target = camera.targetTexture;
        RenderTexture.active = target;
        var image = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
        image.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
        if (file != null)
            File.WriteAllBytes(file, image.EncodeToPNG());
        Color[] pixels = image.GetPixels();
        UnityEngine.Object.DestroyImmediate(image);
        return pixels;
    }

    static float Difference(Color[] a, Color[] b, List<int> pixels) =>
        pixels.Average(i => (Mathf.Abs(a[i].r - b[i].r) + Mathf.Abs(a[i].g - b[i].g) + Mathf.Abs(a[i].b - b[i].b)) / 3);

    // The same frame as a plain mesh with Unity's own Lit shader has to look the same.
    static void MatchesUnityLit(string folder)
    {
        Camera camera = UnityEngine.Object.FindObjectOfType<Camera>();
        GameObject ground = GameObject.Find("Plane");
        ground.SetActive(false);
        foreach (string name in new[] { "FluidMantaflow", "FluidParticles", "FluidPNG16", "FluidPackedEXR16" })
        {
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>($"Assets/Baked/{name}/{name}_VAT.prefab");
            if (prefab == null) continue;
            GameObject instance = UnityEngine.Object.Instantiate(prefab);
            Renderer renderer = instance.GetComponentInChildren<Renderer>();
            MeshFilter filter = instance.GetComponentInChildren<MeshFilter>();
            var vat = new Material(renderer.sharedMaterial);
            var lit = new Material(Shader.Find("Universal Render Pipeline/Lit"));
            foreach (Material m in new[] { vat, lit })
            {
                m.SetColor("_BaseColor", new Color(0.1f, 0.4f, 0.85f));
                m.SetFloat("_Smoothness", 0.8f);
            }
            vat.SetFloat("_AvatAutoPlay", 0);
            vat.SetFloat("_AvatFrame", 17);
            Bounds bounds = renderer.bounds;
            camera.transform.position = bounds.center + new Vector3(0.6f, 0.45f, -1).normalized * bounds.extents.magnitude * 2.2f;
            camera.transform.LookAt(bounds.center);
            Decode(filter.sharedMesh, vat, "FLUID", 17, out Vector3[] p, out Vector3[] n);
            Mesh plain = UnityEngine.Object.Instantiate(filter.sharedMesh);
            plain.vertices = p;
            plain.normals = n;

            renderer.sharedMaterial = vat;
            Color[] ours = Render(camera, $"{folder}/Match_{name}_vat.png");
            renderer.sharedMaterial = lit;
            filter.sharedMesh = plain;
            Color[] unity = Render(camera, $"{folder}/Match_{name}_lit.png");
            List<int> covered = Enumerable.Range(0, unity.Length).Where(i => unity[i].b > 0.3f).ToList();
            float difference = Difference(ours, unity, covered);
            Check($"{name}: lighting matches Unity's Lit shader", covered.Count > 3000 && difference < 0.01f,
                  $"{difference:F4} over {covered.Count} pixels, brightest red {covered.Max(i => ours[i].r):F2} / {covered.Max(i => unity[i].r):F2}");
            UnityEngine.Object.DestroyImmediate(instance);
        }
        ground.SetActive(true);
    }

    // Uses the camera, light and ground left behind by Shots.
    static void Water(string folder)
    {
        Check("water: inspector sees the missing textures",
              !AdvancedVAT.AdvancedVATWaterGUI.HasOpaqueTexture() && !AdvancedVAT.AdvancedVATWaterGUI.HasDepthTexture());
        AdvancedVAT.AdvancedVATWaterGUI.EnableOpaqueTexture();
        AdvancedVAT.AdvancedVATWaterGUI.EnableDepthTexture();
        var pipeline = (UniversalRenderPipelineAsset)GraphicsSettings.defaultRenderPipeline;
        Check("water: inspector enables them", pipeline.supportsCameraOpaqueTexture && pipeline.supportsCameraDepthTexture &&
              AdvancedVAT.AdvancedVATWaterGUI.HasOpaqueTexture() && AdvancedVAT.AdvancedVATWaterGUI.HasDepthTexture());

        Camera camera = UnityEngine.Object.FindObjectOfType<Camera>();
        GameObject ground = GameObject.Find("Plane");
        var checker = new Texture2D(2, 2) { filterMode = FilterMode.Point };
        checker.SetPixels(new[] { new Color(0.9f, 0.85f, 0.75f), new Color(0.3f, 0.3f, 0.35f), new Color(0.3f, 0.3f, 0.35f), new Color(0.9f, 0.85f, 0.75f) });
        checker.Apply();
        var floor = new Material(Shader.Find("Universal Render Pipeline/Lit")) { mainTexture = checker, mainTextureScale = Vector2.one * 50 };
        ground.GetComponent<Renderer>().sharedMaterial = floor;
        // The half-size default blurs what is seen through water, which would hide misalignment here.
        var sharp = new SerializedObject(pipeline);
        sharp.FindProperty("m_OpaqueDownsampling").intValue = 0;
        sharp.ApplyModifiedProperties();
        GameObject post = GameObject.CreatePrimitive(PrimitiveType.Cube);
        var red = new Material(Shader.Find("Universal Render Pipeline/Unlit"));
        red.SetColor("_BaseColor", Color.red);
        post.GetComponent<Renderer>().sharedMaterial = red;

        foreach (string name in new[] { "FluidParticles", "FluidMantaflow", "FluidPNG16", "FluidPackedEXR16" })
        {
            string root = $"Assets/Baked/{name}/{name}";
            if (!File.Exists(root + "_avat.json")) continue;
            AssetDatabase.DeleteAsset(root + "_VAT_Water.mat");
            AssetDatabase.DeleteAsset(root + "_VAT_Water.prefab");
            AdvancedVAT.AdvancedVATImporter.CreateWater(root + "_avat.json");
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(root + "_VAT_Water.prefab");
            Check($"{name}: water prefab", prefab != null);
            if (prefab == null) continue;
            GameObject instance = UnityEngine.Object.Instantiate(prefab);
            Renderer renderer = instance.GetComponentInChildren<Renderer>();
            var baked = renderer.sharedMaterial;
            Check($"{name}: water material defaults", baked.shader.name == "AdvancedVAT/URP Water" &&
                  baked.GetFloat("_WaterRefraction") == 1 && baked.GetFloat("_WaterSceneDepth") == 1);
            baked.SetFloat("_Smoothness", 0.5f);
            baked.SetFloat("_AvatFrames", 1);
            AdvancedVAT.AdvancedVATImporter.Rebuild(root + "_avat.json");
            Check($"{name}: rebuild updates water data, keeps look",
                  baked.GetFloat("_AvatFrames") > 1 && baked.GetFloat("_Smoothness") == 0.5f);
            baked.SetFloat("_Smoothness", 0.95f);

            Bounds bounds = renderer.bounds;
            ground.transform.position = new Vector3(0, bounds.min.y - 0.01f, 0);
            camera.transform.position = bounds.center + new Vector3(0.6f, 0.45f, -1).normalized * bounds.extents.magnitude * 2.2f;
            camera.transform.LookAt(bounds.center);
            post.transform.position = Vector3.Lerp(bounds.center, camera.transform.position, 0.45f);
            post.transform.localScale = new Vector3(0.03f, 2, 0.03f) * bounds.size.magnitude;
            post.SetActive(false);

            Material Clone()
            {
                var m = new Material(baked);
                m.SetFloat("_AvatAutoPlay", 0);
                m.SetFloat("_AvatFrame", 17);
                renderer.sharedMaterial = m;
                return m;
            }
            Material material = Clone();
            foreach (int frame in new[] { 8, 17 })
            {
                material.SetFloat("_AvatFrame", frame);
                Render(camera, $"{folder}/Water_{name}_{frame:D2}.png");
            }
            material.SetFloat("_WaterRefraction", 0);
            Color[] blended = Render(camera, $"{folder}/Water_{name}_blend.png");

            // Triangle order must not show: the depth pass leaves one surface per pixel.
            MeshFilter filter = instance.GetComponentInChildren<MeshFilter>();
            Mesh original = filter.sharedMesh, reversed = UnityEngine.Object.Instantiate(original);
            int[] triangles = original.triangles;
            reversed.triangles = Enumerable.Range(0, triangles.Length / 3).Reverse()
                .SelectMany(t => new[] { triangles[t * 3], triangles[t * 3 + 1], triangles[t * 3 + 2] }).ToArray();
            reversed.bounds = original.bounds;
            filter.sharedMesh = reversed;
            Color[] blendedReversed = Render(camera);
            filter.sharedMesh = original;
            int changed = blended.Where((c, i) => Mathf.Abs(c.g - blendedReversed[i].g) > 0.02f).Count();
            Check($"{name}: water does not depend on triangle order", changed < 20, $"{changed} pixels");

            // Clear water without bending must show the background exactly where it is.
            material = Clone();
            material.SetFloat("_WaterShadow", 0);
            instance.SetActive(false);
            Color[] empty = Render(camera);
            instance.SetActive(true);
            material.SetColor("_EmissionColor", Color.blue * 50);
            Color[] marked = Render(camera);
            material.SetColor("_EmissionColor", Color.black);
            List<int> mask = Enumerable.Range(0, empty.Length).Where(i => marked[i].b > 0.95f && empty[i].b < 0.9f).ToList();
            Check($"{name}: water covers pixels", mask.Count > 3000, $"{mask.Count}");
            material.SetFloat("_Smoothness", 0);
            material.SetFloat("_WaterIOR", 1);
            material.SetColor("_WaterColor", Color.white);
            float clear = Difference(Render(camera, $"{folder}/Water_{name}_clear.png"), empty, mask);
            material.SetFloat("_WaterIOR", 1.33f);
            float bent = Difference(Render(camera), empty, mask);
            Check($"{name}: refraction lines up with the scene", clear < 0.04f && bent > clear * 1.5f, $"straight {clear:F4}, bent {bent:F4}");

            // Colour is absorbed: a blue tint removes red first.
            material.SetColor("_WaterColor", new Color(0.05f, 0.5f, 0.9f));
            material.SetColor("_ScatterColor", Color.black);
            Color[] tinted = Render(camera);
            float red0 = mask.Average(i => empty[i].r), red1 = mask.Average(i => tinted[i].r);
            float blue0 = mask.Average(i => empty[i].b), blue1 = mask.Average(i => tinted[i].b);
            Check($"{name}: water absorbs red before blue", red1 / red0 < blue1 / blue0 - 0.1f, $"red {red1 / red0:F2}, blue {blue1 / blue0:F2}");

            // An object in front of the water must not smear into it.
            instance.SetActive(false);
            post.SetActive(true);
            Color[] postOnly = Render(camera);
            instance.SetActive(true);
            Clone().SetFloat("_WaterIOR", 1.6f);
            Color[] postWater = Render(camera, $"{folder}/Water_{name}_post.png");
            bool Red(Color c) => c.r > 0.6f && c.g < 0.2f && c.b < 0.2f;
            int solid = postOnly.Count(Red), leaked = postWater.Where((c, i) => c.r - Mathf.Max(c.g, c.b) > 0.2f && !Red(postOnly[i])).Count();
            Check($"{name}: object in front does not bleed", solid > 500 && leaked < solid * 0.03f, $"{leaked} of {solid}");
            UnityEngine.Object.DestroyImmediate(instance);
        }
    }

    static Vector3 ToVector(float[] v) => new Vector3(v[0], v[1], v[2]);
}
