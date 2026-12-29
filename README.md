# Advanced VAT

<img src="docs/unity_water.gif" width="800" alt="Unity 裡播放的流體 VAT 與透明水面">

把 Blender 的流體、剛體、布料與角色動畫烘焙成頂點動畫貼圖（VAT），在 Unity URP 裡用 GPU 播放。對應 Houdini Labs VAT 3.0 的 Fluid / Rigid / Soft 模式，另外加上骨骼動畫貼圖（SSDR + BAT）。

工作流程參考 [OpenVAT](https://github.com/sharpen3d/openvat)（Luke Stilson，GPL-3.0），本外掛同樣採 GPL-3.0-or-later，可與 OpenVAT 並存。

| 模式 | 適合 | 貼圖內容 |
|---|---|---|
| **Fluid** | 液體，每格網格都不同 | 每格的點位置與三角形連接 |
| **Rigid** | 碎塊、破壞 | 每個碎塊的位置與旋轉 |
| **Soft** | 布料、軟體 | 每個頂點的位移 |
| **Bone** | 布料、軟體、角色 | 少數骨骼的位置與旋轉 |

**目錄**：[安裝](#安裝)｜[快速上手](#快速上手)｜[烘焙流體](#烘焙流體)｜[剛體](#剛體碎塊)｜[軟體](#軟體布料與變形)｜[骨骼](#骨骼布料軟體角色ssdr--bat)｜[放進 Unity](#放進-unity)｜[輸出內容](#輸出內容)｜[目前限制](#目前限制)

## 安裝

- **Blender 4.2 以上**（在 4.3.2 測試）：`Edit > Preferences > Get Extensions > 右上角 ∨ > Install from Disk`，選從 [Releases](../../releases/latest) 下載的 `AdvancedVAT-Blender-0.12.0.zip`。面板在 3D 視窗側欄（N）的 **Advanced VAT**。
- **Unity URP**（在 2022.3.38、6000.0.42 與 6000.6.3 測試）：把 `unity/AdvancedVAT` 資料夾複製到專案的 `Assets`（Releases 也有打包好的 `AdvancedVAT-Unity-0.12.0.zip`，解壓縮後放進去即可）。

## 快速上手

1. Blender：選取要輸出的物件，例如已經 Bake 並開啟 Mesh 的 Mantaflow Domain，或任何 Geometry Nodes 液體。
2. 側欄 **Advanced VAT > VAT Encoding** 選擇模式，並設定影格範圍。
3. 在 **VAT Output** 設定輸出資料夾，按 **Bake VAT**。
4. Unity：把輸出的資料夾拖進 `Assets`，對 `*_avat.json` 按右鍵 > **Advanced VAT > Rebuild Material and Prefab**。
5. 把產生的 prefab 拖進場景。想要透明水面就再按 **Create Water Material and Prefab**。

## 烘焙流體

| Blender 烘焙（橘色是 VAT 預覽） | Unity 播放 |
|---|---|
| <img src="docs/fluid.gif" alt="Blender 烘焙（橘色是 VAT 預覽）"> | <img src="docs/unity_fluid.gif" alt="Unity 播放"> |

1. 選取流體物件，Mode 選 **Fluid**。可以是：
   - **Mantaflow 液體**的 Domain，需開啟 Mesh 並先 Bake。
   - **Geometry Nodes** 或任何每幀拓撲會變的物件，包含實例。
2. 按 **Analyze Triangles**，按鈕下方會列出最高三角面數、出現在哪一幀、平均值和查找貼圖的大小。改過參數後要重新分析。太高就勾 **Limit Triangles**，超標的幀會自動減面。
3. 設定輸出資料夾，按 **Bake VAT**（Esc 可取消）。

只有點、沒有面的物件無法烘焙，會提示先轉成網格。

## 剛體：碎塊

| Blender 烘焙 | Unity 播放 |
|---|---|
| <img src="docs/rigid.gif" alt="Blender 烘焙"> | <img src="docs/unity_rigid.gif" alt="Unity 播放"> |

1. 每個碎塊是一個獨立物件（例如用 Cell Fracture），做好 Rigid Body 模擬或關鍵影格。
2. 全選碎塊，或 Target 改成 Collection。Mode 選 **Rigid**，按 **Bake VAT**。

碎塊可移動、旋轉、等比縮放。非等比縮放動畫無法儲存，烘焙時會警告。

## 軟體：布料與變形

<img src="docs/soft.gif" width="800" alt="烘焙布料">

1. 選取點數固定的變形物件（布料、形狀鍵、修改器動畫都可以）。
2. Mode 選 **Soft**，設定輸出資料夾，按 **Bake VAT**。

每個頂點每一格都會存一筆，最準確，但頂點和格數多時貼圖會很大。想要更小的貼圖，改用下面的 Bone。

## 骨骼：布料、軟體、角色（SSDR + BAT）

**自動算出骨骼（SSDR）**

| Blender 烘焙 | Unity 播放 |
|---|---|
| <img src="docs/bone.gif" alt="Blender 烘焙"> | <img src="docs/unity_cloth.gif" alt="Unity 播放"> |

**使用現有骨架**

| Blender 烘焙 | Unity 播放 |
|---|---|
| <img src="docs/armature.gif" alt="Blender 烘焙"> | <img src="docs/unity_character.gif" alt="Unity 播放"> |

Mode 選 **Bone**。和 Soft 一樣適合點數固定的變形動畫，但貼圖只存少數骨骼每一格的位置與旋轉（Bone Animation Texture），由 Shader 做蒙皮，每個頂點最多受 4 根骨骼影響。貼圖大小只看骨骼數和格數，和頂點數無關。

| Bones | 作用 |
|---|---|
| **Automatic (SSDR)** | 不需要骨架。從任何變形動畫自動算出骨骼與權重。結果是近似值，細小皺褶可能流失 |
| **From Armature** | 直接使用物件現有的骨架與權重，又快又準。不含形狀鍵等骨架以外的變形，Preserve Volume 和 Bendy Bones 也不支援 |

- **Max Bones**：越多越接近原本的動畫，計算也越久。預設 64。**Iterations** 是改善的次數，沒有進步時會提早停止。
- 烘焙完會列出平均與最大誤差（公尺）。誤差太大時調高 Max Bones，或改用 Soft。
- 計算時間參考：約 2 萬個頂點、250 格、64 根骨骼約 35 秒。
- 貼圖很小，建議 Precision 直接用 **PNG16** 或 **EXR32**；EXR16 的旋轉精度較低。
- 角色有多個物件時，Target 用 Collection 一起烘焙，共用的骨骼只存一次。
- 需要 0.10.0 以上的 Unity 套件。流體每格的網格都不同，不能用這個模式。

## 貼圖需要是正方形或 2 的次方嗎？

不需要，也不建議補滿。2 的次方是為了壓縮格式和 mipmap，而 VAT 貼圖兩者都不能用，補滿只會浪費記憶體。需要注意的只有：

- 引擎不可縮放貼圖。Unity 的 **Non-Power of 2** 必須是 None、**Max Size** 不可小於貼圖，Rebuild 選單會自動設好。
- 長邊不可超過目標平台的上限，由 **Max Texture Size** 控制。手機建議 4096 以下。

## 放進 Unity

1. 把烘焙出的整個資料夾拖進 `Assets`。
2. 對 `*_avat.json` 按右鍵 > **Advanced VAT > Rebuild Material and Prefab**（可以一次選多個）。它會設定貼圖和模型，並產生 `*_VAT.mat` 與 `*_VAT.prefab`。
3. 把 prefab 拖進場景。

- **只有按下選單時才會執行一次**，平常不會自動修改任何設定，之後手動改的貼圖設定會保留。只處理 JSON 裡列出的檔案，不影響專案裡的其他貼圖和模型。
- **重新烘焙後要再按一次**，否則材質還是舊的資料，畫面會錯亂（Console 會提醒）。貼圖設定會恢復成正確值；材質上的顏色與播放設定會保留。
- 需要修正邊界或補回三角形時（剛體、軟體、舊的流體檔案），會多出 `*_VAT_Mesh.asset`，prefab 會改用它，請勿刪除。

`Auto Play` 關掉後可用 `_AvatFrame` 由腳本或 Timeline 控制。只播一次的特效：關 `Loop`，觸發時把 `_AvatTimeOffset` 設成 `Time.timeSinceLevelLoad`。

### 透明水面（只限流體）

<img src="docs/unity_water.gif" width="800" alt="透明水面材質">

1. 對 `*_avat.json` 按右鍵 > **Advanced VAT > Create Water Material and Prefab**，會多出 `*_VAT_Water.mat` 與 `*_VAT_Water.prefab`，原本的不透明版本不受影響。之後重新烘焙並按 Rebuild，兩份材質都會更新資料。
2. 折射需要 URP Asset 開啟 **Opaque Texture**。建立時若沒開，材質會先用一般半透明；在材質勾選 Refraction 後，按警告下方的 **Enable in URP Asset** 即可。這會修改專案的 URP Asset。

| 參數 | 作用 |
|---|---|
| Water Color / Color Distance | 光走過 Color Distance 公尺後剩下的顏色；距離越短，水色越深 |
| Max Thickness | 假設的水體厚度，同時影響水色深淺與折射幅度 |
| Scatter Color | 水本身的混濁顏色，黑色代表完全清澈 |
| Refraction / Index of Refraction | 扭曲背景；1 為不扭曲，水是 1.33 |
| Scene Depth | 水碰到地面或物體時變薄，並避免前方物體被拖進水裡。需要 **Depth Texture**，且 Renderer 的 Depth Texture Mode 不能是 After Transparents（同一個按鈕會一起設定） |
| Shadow Strength | 預設 0（不投影）。陰影貼圖沒有半透明，所以用網點模擬，近看有顆粒感 |

- 背景看起來偏糊：把 URP Asset 的 **Opaque Downsampling** 設為 None（預設會縮小一半）。
- 厚度是依表面朝向估算，不是真實厚度。每個像素只畫最前面一層水面，看不到後方的第二層。
- 折射模式看不到水後面的其他透明物件（粒子、玻璃、另一灘水），因為 Opaque Texture 只含不透明物件。關閉 Refraction 就看得到。

## 輸出內容

| 檔案 | 內容 |
|---|---|
| `*.fbx` | 靜態網格。UV0 留給一般貼圖，UV1 是 VAT 座標，剛體的 UV2/UV3 是 pivot。骨骼的 UV1/UV2 是骨骼編號，UV3/UV4 是權重 |
| `*_position` | 流體：每幀不重複的點位置。剛體：pivot 位置，A 為縮放。軟體：相對第一幀的位移。骨骼：每根骨骼的位置，A 為縮放，最後多一段存 pivot |
| `*_lut.png` | 流體專用。每個三角形角點對應到第幾個點（24-bit，存在 RGB） |
| `*_normal.png` | 流體與軟體的法線。勾選 **Pack Normals** 時不輸出，改存在 `*_position` 的 Alpha |
| `*_rotation` | 剛體與骨骼的四元數 |
| `*_avat.json` | 尺寸、範圍、FPS。單位與軸向已轉成目標引擎的物件空間 |

**Pack Normals**（VAT Output 面板）把法線壓縮後放進 position 貼圖原本空著的 Alpha，少一張貼圖。切換 Precision 時會自動設成建議值：

| Precision | 預設 | 法線最大誤差（分開存是 0.4°） |
|---|---|---|
| PNG16 | 開 | 0.6° |
| EXR32 | 開 | 0.2° |
| EXR16 | 關 | 2.6°，光滑反光的表面可能看得出稜角 |

用了 Pack Normals 的檔案需要 0.6.0 以上的 Unity 套件；舊檔案在新套件中照常使用。`_lut` 在 Unity 中每格只佔 2 bytes（每幀超過 65,536 個點時為 4 bytes），舊檔案也會自動套用。

流體網格的面數等於最忙的那一幀；其他幀用不到的三角形會縮成一點，不會被畫出來。還沒套用 VAT 材質時，流體網格看起來是平均散布在活動範圍內的小三角形，這是正常的：這樣引擎匯入時不會刪掉任何三角形，邊界也等於整段動畫的範圍。

精度：EXR16 的誤差約為動畫範圍的 1/3500（6 m 約 1.6 mm），PNG16 記憶體相同但約 1/80000，大場景建議用 PNG16。

## 目前限制

- 流體不做幀間插值，因為每幀拓撲不同。慢動作需要提高模擬幀數。
- 流體沒有 UV 與多材質，請用三平面投影或純色材質。
- 剛體插值走最短路徑，單幀旋轉超過 180° 時，幀與幀之間的方向會錯（整數幀仍正確）。
- Unity shader 只有 URP（不透明 Lit，以及流體用的透明水面），沒有 HDRP 或 Shader Graph 版本，也沒有 motion vector。
- Unreal 與 glTF 選項只轉換座標，沒有附 shader，也沒有在引擎內測試過。

## 測試

```
blender -b --factory-startup -P tests/test_bake.py -- <輸出資料夾> [particles|instances|points|mantaflow|rigid|soft|bones|armature|errors ...]
```

`tests/unity/Editor/AvatTest.cs` 會在 Unity 用 GPU 解碼，並與 Blender 原始模擬逐頂點比對，用法寫在檔案開頭。

## 授權

[GPL-3.0-or-later](LICENSE)。工作流程參考 [OpenVAT](https://github.com/sharpen3d/openvat)（Luke Stilson）。
