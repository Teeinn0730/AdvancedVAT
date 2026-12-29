# Advanced VAT

<img src="docs/unity_water.gif" width="800" alt="Unity 裡播放的流體 VAT 與透明水面">

把 Blender 的流體、剛體、布料與角色動畫烘焙成頂點動畫貼圖（VAT），在 Unity URP 裡用 GPU 播放。對應 Houdini Labs VAT 3.0 的 Fluid / Rigid / Soft 模式，另外加上骨骼動畫貼圖（SSDR + BAT），並附一套類似 Unity Particle System 的粒子系統來製作流體。

工作流程參考 [OpenVAT](https://github.com/sharpen3d/openvat)（Luke Stilson，GPL-3.0），本外掛同樣採 GPL-3.0-or-later，可與 OpenVAT 並存。

| 模式 | 適合 | 貼圖內容 |
|---|---|---|
| **Fluid** | 液體，每格網格都不同 | 每格的點位置與三角形連接 |
| **Rigid** | 碎塊、破壞 | 每個碎塊的位置與旋轉 |
| **Soft** | 布料、軟體 | 每個頂點的位移 |
| **Bone** | 布料、軟體、角色 | 少數骨骼的位置與旋轉 |

**目錄**：[安裝](#安裝)｜[快速上手](#快速上手)｜[粒子系統](#粒子系統)｜[烘焙流體](#烘焙流體)｜[剛體](#剛體碎塊)｜[軟體](#軟體布料與變形)｜[骨骼](#骨骼布料軟體角色ssdr--bat)｜[放進 Unity](#放進-unity)｜[輸出內容](#輸出內容)｜[目前限制](#目前限制)

## 安裝

- **Blender 4.2 以上**（在 4.3.2 測試）：`Edit > Preferences > Get Extensions > 右上角 ∨ > Install from Disk`，選從 [Releases](../../releases/latest) 下載的 `AdvancedVAT-Blender-0.11.1.zip`。面板在 3D 視窗側欄（N）的 **Advanced VAT**。
- **Unity URP**（在 2022.3.38、6000.0.42 與 6000.6.3 測試）：把 `unity/AdvancedVAT` 資料夾複製到專案的 `Assets`（Releases 也有打包好的 `AdvancedVAT-Unity-0.11.1.zip`，解壓縮後放進去即可）。

## 快速上手

1. Blender：側欄 **Advanced VAT > Add Particle System > Fountain**，調整到喜歡的樣子。
2. Render 模組的 **Render As** 選 **Liquid Surface**，再按 **Set Up Fluid VAT**。
3. 設定輸出資料夾，按 **Bake VAT**。
4. Unity：把輸出的資料夾拖進 `Assets`，對 `*_avat.json` 按右鍵 > **Advanced VAT > Rebuild Material and Prefab**。
5. 把產生的 prefab 拖進場景。想要透明水面就再按 **Create Water Material and Prefab**。

## 粒子系統

類似 Unity Particle System 的模組式粒子，核心是 Geometry Nodes 模擬區。

<img src="docs/particles.gif" width="800" alt="新增噴泉粒子並包成液體">

1. **Particle System > Add Particle System**，選 Fountain（噴泉）、Burst（爆發）或 Drift（飄散）。
2. 調整下面的模組，按 **Restart** 從頭播放。模擬必須從第一幀依序算，改了設定要重播才會完整套用。
3. 想自由拖時間軸就按 **Cache**。快取存在時改設定不會有反應，先按垃圾桶清掉。

| 模組 | 內容 |
|---|---|
| Main | 時長、循環、壽命／速度／大小的隨機範圍、Gravity（1 = 9.81 m/s²）、Drag 阻力、Force 固定外力、上限、World／Local 空間 |
| Emission | 每秒數量 Rate，以及 Burst（時間、次數、間隔） |
| Shape | Cone、Sphere、Hemisphere、Box、Mesh Surface（從另一個物件的表面平均噴出） |
| Size／Speed／Color over Lifetime | 曲線與色帶，橫軸是生命的 0 到 1 |
| Noise | 捲曲亂流。Strength 是加速度，配合一點 Drag 比較好控制 |
| Collision | 把障礙物放進一個 Collection 再指定。反彈、摩擦、碰到就消失 |
| Dissolve | 讓水破洞、斷成水滴再消失，見下方[溶解](#溶解) |
| Render | Points（快速預覽）、Mesh（每顆一個物件）、Liquid Surface（包成一整塊液體） |

亂流與碰撞：

<img src="docs/forces.gif" width="800" alt="粒子碰撞與亂流">

- 所有數值都能打關鍵影格；曲線和色帶不行。
- **噴發形狀預覽**：選取粒子物件時，視窗會用水藍色線條畫出噴發形狀。可在 Shape 模組的 **Show Shape** 關閉。線條只供查看，不能拖曳。
- **顏色與 Alpha**：外掛會自動加上讀取粒子顏色的材質，要切到 Material Preview 或 Rendered 才看得到，Solid 模式不顯示。已經有自己材質的物件不會被更換；舊檔案沒有材質時，按 **Add Color Material**。Mesh 模式沿用該物件自己的材質。
- 用 Cycles 渲染很多重疊的透明粒子時若出現黑斑，把 **Transparent Bounces** 調高（預設 8）。
- 粒子帶有 `particle_color`、`size`、`age`、`lifetime`、`velocity` 屬性，材質可用 Attribute 節點讀取（Mesh 模式選 Instancer）。包成 Liquid Surface 後只保留 `particle_color`。舊名稱 `color` 仍保留在粒子上，但 Cycles 會讀成黑色。
- 複製粒子物件時曲線會共用，按 **Make Curves Unique** 分開。

### Shape 的弧度設定

<img src="docs/shape.gif" width="800" alt="切換 Shape 的弧度與模式">

Cone、Sphere、Hemisphere 有這些設定，名稱和作用比照 Unity：

| 參數 | 作用 |
|---|---|
| Radius Thickness | 0 只從外緣噴出，1 從整個範圍噴出。0.8.0 以前叫 Volume，舊檔案會自動改名 |
| Arc | 噴出範圍的角度，360 是整圈。從本地 X 軸開始逆時針計算 |
| Mode | **Random** 隨機；**Loop** 沿著弧繞圈；**Ping-Pong** 來回移動；**Burst Spread** 把同一格出生的粒子平均分開，適合搭配 Burst |
| Speed | Loop 和 Ping-Pong 才會出現。1 是每秒走完一次弧，負數反向 |
| Spread | 只在固定間隔噴出。0 不限制，0.25 是每隔四分之一段弧 |

### 拉條的安全範圍

拖曳只能在安全範圍內移動；要更大或更小，**雙擊欄位直接打字**，不受限制。打字超出範圍後，拉條會暫時延伸到該數值附近。

| 參數 | 可拖曳範圍 | 超出時的影響 |
|---|---|---|
| **Voxel Size** | 0.03 到 1 | **最危險**。減半約 4 倍面數、8 倍運算。預設噴泉 0.01 約 57 萬面，0.005 以下會卡死 |
| **Size Min／Max**、**Surface Radius** | 0.01 到 0.3、0.5 到 3 | 相對 Voxel 越大越慢，會和 Voxel Size 相乘 |
| Rate、Burst Count、Max Particles | 到 2000、10000、20000 | 粒子越多越慢；Max Particles 是總量的保險 |
| Lifetime | 到 10 秒 | 活得越久，同時存在的粒子越多 |
| Noise Octaves | 到 4 | 變慢，但不至於卡死 |
| Smooth Iterations | 到 20 | 幾乎不影響速度 |
| Curvature Smooth、Curvature Size | 到 1、0.1 到 2 | 開啟後每幀多花約 3 到 5 倍時間，網格越細差越多；預設 0，不花時間 |

其他參數（重力、阻力、速度、形狀等）不太影響效能，範圍只是方便拖曳。打字輸入很小的 Voxel 前請先存檔，並一次減一點。

**參數會相乘**：預設噴泉單獨拉一個參數到底，通常仍在 1 秒內；但把數量、壽命、大小、Surface Radius 都拉到最大，同時 Voxel 拉到最小，負擔會非常大，這時由下面的攔截保護。

### 溶解

| Blender 調整 Strength（先 Drops，後 Holes） | Unity 播放 |
|---|---|
| <img src="docs/dissolve.gif" alt="Blender 溶解"> | <img src="docs/unity_dissolve.gif" alt="Unity 播放溶解"> |

在粒子包成液體**之前**，用 3D Voronoi 圖案縮小粒子。水會真的斷開，斷口再由融合與平滑收圓。

```
遮罩     = smoothstep(Edge - Softness, Edge + Softness, saturate(Voronoi + Strength))
粒子大小 = 原本大小 × 遮罩
```

| 參數 | 作用 |
|---|---|
| **Strength** | **1 完全不溶解，-1 完全消失**。打關鍵影格從 1 到 -1 就是一次完整的溶解 |
| By Age | 讓粒子隨年齡溶解。Strength 設 1、By Age 設 1 時，水離開噴口越久越破碎 |
| Pattern | **Drops** 縮成一塊塊再消失；**Holes** 開出圓洞，剩下網狀再撕裂 |
| Follow | **Water** 圖案跟著水流動；**Fixed** 圖案固定在空間中，水從中穿過 |
| Pattern Size | 圖案的大小，單位是公尺。水比較小時要跟著調小，否則會整塊一起消失 |
| Distortion | 打亂圖案，避免看出規則的格子 |
| Edge / Softness | 溶解的門檻與柔和度。Softness 0 是硬邊，粒子直接消失；越大越是逐漸變細 |

- 調整這些參數不需要重新模擬。烘焙時會把溶解一起存進 VAT，Unity 不需要額外設定，但之後無法在 Unity 調整。
- 柔邊是「逐漸變細」，不是半透明。最小的破洞約等於粒子大小，想要更細就用更小、更多的粒子。
- 粒子速度差異大或亂流很強時，跟著水的圖案會逐漸散開；想要整齊的大塊就調大 Pattern Size。
- 只適用這套粒子系統，不適用 Mantaflow。

### 液體平滑

左邊關閉 Curvature Smooth，右邊開啟：

<img src="docs/smoothing.gif" width="800" alt="Curvature Smooth 開關比較">

平滑分成兩段，各自獨立：

| 參數 | 作用 |
|---|---|
| **Smooth Iterations** | 平均整個表面，和 0.6.3 以前相同。越高越平滑，也越細瘦 |
| **Curvature Smooth** | 只處理尖端。0 是關閉（預設），1 最強。很吃效能，建議調整時關閉，烘焙前再開 |
| **Curvature Size** | 多薄才算尖端，單位是 Voxel，預設 0.4。調高會收得更乾淨，但斷開的細長水柱也會跟著縮短；調低則保留較多水柱 |

水柱斷開時會留下細針。Curvature Smooth 會量每一點的厚度，太薄的地方就縮回水面，過渡範圍也跟著平滑，其他地方不動。兩端都連著水的細柱收不回去，所以不會被弄斷。整塊都很薄的小碎片會變成等量的圓水滴；整片都很薄的大塊水絲則保留原樣，以免整片消失。面數和點的連接完全不變。

### 播放控制面板

<img src="docs/playback.gif" width="800" alt="播放控制面板">

選取粒子物件時，3D 視窗右下角會出現和 Unity 相似的浮動面板。拖曳標題列可以移動，按三角形可以收合，側欄的 **Playback Panel** 可以整個關閉。

| 項目 | 作用 |
|---|---|
| Play / Pause、Restart、Stop | 播放或暫停、從頭播放、停止並回到第一格 |
| Playback Speed | 預覽速度，不影響模擬結果、算圖或 VAT。在文字或數字格上左右拖曳，或點一下數字格打字輸入 |
| Playback Time | 從第一格算起的秒數，操作方式同上，往回拖直接取用算好的影格，往後拖會補算還沒算過的部分 |
| Particles、Speed Range | 目前的粒子數與速度範圍（Mesh 模式不顯示速度） |
| Resimulate | 改變會影響模擬的設定後，自動從第一格重算到目前這一格 |
| Show Bounds | 用黃色線框標出粒子的範圍 |
| Show Only Selected | 在視窗中隱藏其他粒子物件，不影響算圖 |

- 播放範圍就是時間軸的 Start 到 End，播到最後會從頭循環。時間是整個場景共用的，所以所有粒子物件會一起播放。
- 重算時中途只算粒子，液體表面只在最後一格計算。重算較久時，會等你停下拖曳再開始，過程中標題顯示 Resimulating...。
- 已經設關鍵影格的數值，要修改關鍵影格才會觸發重算。

### 負擔預估與攔截

<img src="docs/guard.gif" width="800" alt="負擔過高時自動改用點顯示">

面板上方的 **Liquid Cost** 會在計算之前估出液體最滿時的負擔，Points 模式下也看得到。

| 等級 | 估計面數 | 每幀大約 |
|---|---|---|
| Light 輕 | 30 萬以下 | 0.5 秒內 |
| Medium 中 | 100 萬以下 | 1.6 秒內 |
| Heavy 重 | 300 萬以下 | 5 秒內 |
| Dangerous 危險 | 超過 300 萬 | 5 秒以上，可能卡死或用光記憶體 |

- **危險時不會計算液體**，先改用點顯示，數值不會被更改。烘焙也會先擋下並說明原因。
- 確定要算就按 **Compute Anyway**（請先存檔）。這只同意目前的負擔，之後調得更重會再次攔截。按 **Protect Again** 可收回。
- 上表是有開 Curvature Smooth 的時間；預設關閉時約為五分之一。
- 估算以粒子不重疊為準，擠在一起的液體實際會輕很多。秒數和記憶體來自開發時的電腦，僅供參考，也不含畫面繪製的時間。
- 只保護這套粒子系統的 Liquid Surface。Mesh 模式、Mantaflow 不在保護範圍。

**烘成 VAT**：Render As 選 Liquid Surface 或 Mesh，按 **Set Up Fluid VAT**，設定輸出資料夾後按 **Bake VAT**。

限制：沒有拖尾、子發射器與粒子互撞。碰撞只檢查粒子自己的移動路徑，快速移動的障礙物可能穿過粒子。碰撞物件不要放進粒子物件自己。粒子物件請保持縮放為 1。

## 烘焙流體

| Blender 烘焙（橘色是 VAT 預覽） | Unity 播放 |
|---|---|
| <img src="docs/fluid.gif" alt="Blender 烘焙（橘色是 VAT 預覽）"> | <img src="docs/unity_fluid.gif" alt="Unity 播放"> |

1. 選取粒子物件（Render As 設為 Liquid Surface），Mode 選 **Fluid**；按 **Set Up Fluid VAT** 會自動設好。
2. 按 **Analyze Triangles**，按鈕下方會列出最高三角面數、出現在哪一幀、平均值和查找貼圖的大小。改過參數後要重新分析。太高就勾 **Limit Triangles**，超標的幀會自動減面。
3. 設定輸出資料夾，按 **Bake VAT**（Esc 可取消）。

也可以直接選 Mantaflow 液體的 Domain（需開啟 Mesh 並先 Bake），或任何每幀拓撲會變的物件，例如 Geometry Nodes。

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
blender -b --factory-startup -P tests/test_bake.py -- <輸出資料夾> [particles|mantaflow|rigid|soft|bones|armature|errors|emission|shapes|motion|collision|emitter_vat|emitter_speed|sliders|guard|dissolve|old_file ...]
```

`tests/unity/Editor/AvatTest.cs` 會在 Unity 用 GPU 解碼，並與 Blender 原始模擬逐頂點比對，用法寫在檔案開頭。

## 授權

[GPL-3.0-or-later](LICENSE)。工作流程參考 [OpenVAT](https://github.com/sharpen3d/openvat)（Luke Stilson）。
