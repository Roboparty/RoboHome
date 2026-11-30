# RPLAN 户型库转换工具

本目录提供 RPLAN 转换、筛选、家具可用墙段筛查和测试脚本。
全量 JSON 和原始数据不随代码发布，请按下述步骤自行生成。

## 输入与环境

输入 `data.mat` 是 **Graph2Plan** 项目公开发布的 **RPLAN 预处理数据**
（80,788 条原始户型），请从 Graph2Plan 官方仓库/RPLAN 数据申请页获取。
请遵守原数据集的使用条款；本工具不下载、打包或重新分发原始文件。

使用已有的 Python 科学计算环境：转换脚本需要 NumPy、SciPy 和 Shapely 2
（使用 `contains_xy`、`make_valid`）；筛选脚本还会导入本项目的原生生成代码及其依赖。
完整生成请使用与引擎兼容的运行环境；纯 Python
测试可以独立运行，缺少 NumPy 或 Shapely 2 时转换测试会明确 skip。

```sh
# 从仓库根目录执行；输出目录应在代码仓库之外。
export RPLAN_MAT=../datasets/rplan/data.mat
OUT=../floorplan-libraries
bash tools/rplan_library/build_conventional.sh "$OUT" "$PWD"
```

`RPLAN_MAT` 是两个 shell 驱动的必填环境变量，缺失或文件不存在会在启动转换前
给出清楚的错误。单独调用转换器时使用必填参数 `--mat "$RPLAN_MAT"`。
脚本使用 `PATH` 上的 `python3` 和相对自身位置定位的脚本；输出、代码树、MAT
路径都支持相对路径和空格。默认启动 16 个 worker；想控制并行度时使用下面的逐步命令。
转换失败会立即停止，细节在相应 `.log` 文件。
按 16 进程规划预算时，建议每档转换和筛选预留**数十分钟至数小时**；
一键脚本顺序运行三档，需要更久。实际耗时取决于
CPU、磁盘与引擎版本。查看 `$OUT/t<TIER>.*.log` 和 `$OUT/progress.log` 跟踪进度。

## t100 / t120 / t150

`build_conventional.sh` 为每个目标面积级别依次生成：

1. `t<TIER>.converted.json`：原始多边形转换成矩形房间；balanced profile，
   `--min-retained 0 --extra-bedroom-area 0 --scale-range 0.076 0.092`。
2. `t<TIER>.screened.json`：沿原生壳体代码做拓扑、尺寸、门窗、连通性和可用整墙预检。
3. `t<TIER>.json`：在筛选库上，保留房间可直接到达起居空间、房间面积和比例
   符合 `proportions.py` 中该级规则的常规子集。

输出数量随转换参数、筛选规则和引擎版本而变化；以生成日志中的统计为准。

目标面积用于缩放，不意味着最终面积恰好等于 100/120/150 m²。
常规子集的总面积区间分别为 90–112、112–135、135–170 m²，其他比例规则见 `proportions.py`。
**文字输入推荐 `t100.json`（常规档）**，在原生预检后进一步筛选房间连通性、
面积与比例。生成后设置：

```sh
export RHG_RPLAN_SEEDS="$OUT/t100.json"
```

需要更大覆盖面时可改为 `RHG_RPLAN_SEEDS="$OUT/t100.screened.json"`，
生成库的数量和大小以本地输出为准。

逐步生成单个级别（将 `TIER` 改成 `120` 或 `150` 即可）：

```sh
TIER=100
mkdir -p "$OUT"
python3 tools/rplan_library/convert_rplan.py \
  --mat "$RPLAN_MAT" --out "$OUT/t${TIER}.converted.json" \
  --min-retained 0 --workers 16 --profile balanced --target-area "$TIER" \
  --extra-bedroom-area 0 --scale-range 0.076 0.092
python3 tools/rplan_library/screen_library.py --src "$PWD" \
  --library "$OUT/t${TIER}.converted.json" --out "$OUT/t${TIER}.screened.json" --workers 16
python3 tools/rplan_library/filter_conventional.py \
  --library "$OUT/t${TIER}.screened.json" --tier "$TIER" --out "$OUT/t${TIER}.json"
python3 tools/rplan_library/proportions.py --library "$OUT/t${TIER}.screened.json" --tier "$TIER"
```

这些预检不启动 Blender，并非逐项 build-shell 保证。若需要构建验证后的子集，先完成
Blender 壳体构建，拿到含 `plan_id` 和 `passed` 的 JSONL（或带 `rows` 的 JSON）报告，再运行：

```sh
python3 tools/rplan_library/filter_library.py --library "$OUT/t100.screened.json" \
  --report "$OUT/shell-check.jsonl" --out "$OUT/t100.verified.json"
```

报告中未提及的户型也会被删除。

## 可用整墙筛查

`usable_walls.py` 的 `check_usable_walls(plan, approximate=False)` 对每个矩形房间的
W/E/S/N 四边合并门洞、开敞连通和阳台开口的占用区间，计算剩下的最长连续墙段。
N 对应 y1，S 对应 y0，沿用原生坐标约定。每个洞口两端额外扣除
`DOOR_MARGIN_M = 0.1` m，超出房间边界的部分截断；重叠占用不重复扣减。
窗户不缩短普通可用墙段，但会缩短单独记录的无窗墙段，窗户不额外加余量。

阈值都是该模块的常量，比较包含等号：

| 房间 | 条件 | 常量 |
| --- | --- | --- |
| 客厅 | 一边连续墙段至少 2.4 m，另一边连续无窗墙段至少 1.6 m | `LIVING_SOFA_MIN_M`、`LIVING_TV_MIN_M` |
| 主卧、次卧、儿童房等 bedroom 类型 | 一边连续墙段至少 2.0 m | `BEDROOM_MIN_M` |
| 餐厅 | 一边连续墙段至少 1.2 m，或房间短边至少 2.6 m | `DINING_WALL_MIN_M`、`DINING_CENTER_MIN_SIDE_M` |

客厅必须使用两条不同的边；同一边即使很长也不能同时充当两项。
2.4/1.6 m 分别给沙发和电视柜预留连续位置，2.0 m 用于床头，1.2 m 用于靠墙餐桌；
短边 2.6 m 允许餐桌居中。这些是家具摆放前的必要空间门槛，不是家具碰撞、朝向、
沙发与电视相对位置或机器人通行的充分保证。厨房、卫生间、阳台和走廊只记录墙段，
本检查没有为它们新增家具阈值。

筛查复用现有 `screen_library.evaluate` 的实际原生调用：`validate_plan`、
`add_plan_topology(include_windows=True)`、`score_rplan_topology_v16_12`、
`apply_scene_envelope_contract_v16_21p`、`build_metric_layout_contract_v14` 和
`validate_connectivity`。短接触修复完成后，在 `final` 上检查，包含原生入户门和窗户；
优先使用实际 `open_interval_m`，不把仅相邻但未选门的公共墙算成洞口，
不扣除被原生规则封闭的次要阳台接触。
输入中已有固定门窗时，与建壳一致复用 `adaptive_shell.restore_authored_openings`
在原生默认洞口之后恢复它们，再做连通性和墙段检查；若真实 RPLAN 门批次导致图不连通，
与建壳一致回退到原生门，保留其他固定洞口，并记录 `authored_doors_rejected`。

```sh
python3 tools/rplan_library/screen_library.py --src "$PWD" \
  --library "$OUT/t100.converted.json" --out "$OUT/t100.screened.json" \
  --usable-walls reject
```

`--usable-walls {off,flag,reject}` 默认 `reject`：不满足的户型被剔除，
`rejected_by_reason` 记录首个失败房间的 `no_usable_wall:<room_id>`。
`flag` 保留户型并在 `rplan_screening.usable_wall_check` 记录全部失败原因及四边明细；
`reject` 对保留户型也记录明细。`off` 跳过本项，检查字段为 `null`。
原有窗户、拓扑和尺寸检查仍执行。

合成测试可在仓库根目录运行：

```sh
python3 -B -m unittest discover -s tools/rplan_library -p 'test_*.py' -v
```

真实数据回归从仓库外的 `fixtures_rplan/` 读取可选本地记录；没有授权数据时跳过。

## 接入真实室内门

`rplan_doors.py` 从原始 RPLAN 的 256×256 RGBA PNG 提取真实入户门和室内门位置，
再接入已转换的矩形户型库。需要已有的 NumPy 和 Pillow；Pillow 只在读取图片时导入，
不需要 SciPy、Shapely 或生成器运行环境。脚本不下载或分发原始图片。

建议先完成上面的转换（及所需筛选），再生成带门库，最后让 `RHG_RPLAN_SEEDS`
指向带门库。从仓库根目录执行，例如：

```sh
python3 tools/rplan_library/rplan_doors.py \
  --library "$OUT/t100.json" \
  --png-dir "${RHG_RPLAN_ROOT}/png" \
  --out "$OUT/t100.with_doors.json" \
  --report "$OUT/t100.doors_report.json" --workers 16 \
  --max-snap-m 1.5
export RHG_RPLAN_SEEDS="$OUT/t100.with_doors.json"
```

输入输出均为 `{"plans":[...]}` 库。每个 plan 用 **`rplan_source_id`** 查找
`<png-dir>/<id>.png`，不从 `plan_id` 的记录索引猜文件名。缺少来源 ID、缺图、
缺少有效的 `rplan_conversion.origin_px` / `scale_m_per_px` 时原样保留；
部分已有库没有 origin，需先用当前转换器重新转换才能接门。默认遇到已有
`doors` 字段（包括空列表）原样保留，便于重复运行。没有成功门的 plan 不新增字段。

对已固化程序门的库，在上述命令中增加 **`--replace-existing`**：室内门仅在真实门成功
接入同一房间对时，替换 `source == "circulation_graph_selected_v8"` 的旧门；
房间对不区分 `room_ids` 顺序。真实入户门成功映射时，会替换
`v14_3_public_exterior_entry` 入户门，即使两者属于不同房间；没有旧程序入户门时追加。
其他来源的门（包括已经接入的真实门）原样保留；已有 authored 外门时不再添加入户门。
未匹配成功的旧门继续保留，不向已有 `doors` 的户型添加新的房间对。
同一房间对如含其他来源的门，也保留该对的旧门，分量记为
`not_replaceable_door_pair`。只有其他来源门或空 `doors` 的户型也可新增真实入户门；
没有成功接入项时才记为 `existing_doors`。
该开关不绕过缺图、坐标元数据、原生拓扑或共享墙校验。

输出保留输入 JSON 的其他原始字节，包括字段顺序、数值写法、缩进和换行：
无 `doors` 时仅在成功的 plan 内插入该字段；替换模式改写成功替换的旧门对象，
必要时追加真实入户门或删除重复的程序入户门及分隔逗号，
保留其他门对象及周围空白的原始字节。不更新 plan 数量或其他元数据。

提取使用通道 1 的类别 17（室内门）和类别 15（入户门）做 **4 连通**分量；宽大于高视为水平墙 H，否则为 V。
像素区间包含两端像素中心，不做半像素偏移。沿分量中线的法线，从两侧边界外
各搜索最多 12 px，取第一个实例 ID 非零且类别为 0–11 的房间像素；
室内门没有两个不同实例的分量跳过并计数。坐标按 `(像素 - origin_px) * scale_m_per_px`
转换，x 对列、y 对行，不翻转。每一侧先按下表筛选类别兼容的 plan 房间，
再匹配距离最近、距离不超过 **0.6 m** 的房间矩形；任一侧找不到兼容房间时记为
`room_not_found`，不再因最近房间类别不符产生 `incompatible_category`。
距离为采样点到矩形的欧氏距离，矩形内为 0；矩形距离相同时按到中心的距离、
最后按 `rooms` 顺序决定。

类别 15 只要求一侧采样到房间实例，另一侧视为室外；这类分量按房间实例重叠和
外墙可用段映射为单房间外门。类别 17 仍要求两侧为不同房间实例。

| PNG 房间类别 | 兼容的 plan room_type |
| --- | --- |
| 1 master、5 child、6 study、7 second、8 guest | `master_bedroom`、`guest_bedroom`、`bedroom`、`bedroom_*` |
| 3 bathroom | `bathroom` |
| 2 kitchen | `kitchen` |
| 0 living、4 dining、10 entrance | `living_room`、`dining_room`、`hallway` |
| 9 balcony | `balcony`（匹配后仍跳过所有阳台对） |
| 11 storage | `storage` |

真实室内门可替换原生循环图选择的房间对，也可接入不同的合法共享墙房间对；
`differs_from_native` 记录后者数量。脚本轻量复现
`rhg_task_contract_generate_v16_1p_procedural_pure.py` 的 `door_score`、
`choose_door_adjacencies` 和强制补充房间入口规则，不导入该大模块。
living–dining、kitchen–dining、kitchen–living 及 plan 自定义的
`open_room_type_pairs` 均跳过；所有阳台对跳过，阳台开口规则不变。
同样遵守原生 `FORBIDDEN_DOOR_TYPE_PAIRS`：kitchen–bathroom、
master_bedroom–guest_bedroom、bathroom–master_bedroom、bathroom–guest_bedroom。
同一房间对的有效分量只取像素数最多的一项，相同则取扫描顺序第一项。

接门要求两矩形边重合（浮点容差 1e-6 m）、共享墙方向与像素门一致，
重叠长度至少 `1.0 + 2 * margin_m` m（默认 margin 为 0.1 m）。
将原始门中心正交投影到共享墙，再把 1.00 m 区间夹在
`[lo + margin_m, hi - margin_m]` 内。起点向厘米网格舍入并夹紧到可行范围，
终点在整数厘米中加 100，因此两端的十进制差恒为 1.00 m；
无可行厘米区间或墙线不在厘米网格上的旧几何会跳过。
`attach_doors(plan, doors_px, margin_m=0.1, replace_existing=False, max_snap_m=1.5)` 可在 Python 中
调整 margin、开启旧程序门替换。`max_snap_m` / `--max-snap-m` 保留以兼容已有调用，
默认 **1.5 m**，要求有限且非负；它只适用于新增吸附救回，不能限制旧版已经能接入的门。
当前没有可单靠沿墙平移救回的旧拒绝类型，因此改变此参数不会改变室内门结果。
原图通道 1 的类别 **15** 会作为入户门提取：优先
映射到 living/dining/hallway 的未与其他房间共享的外墙，没有合适公共房间时再
尝试其他非卧室、非卫生间房间。门宽固定为 1.0 m，中心尽量靠近原图位置并夹在
外墙可用段内，离墙角至少 0.1 m，与已有门窗间隔至少 0.4 m；没有合法外墙时不添加，并在报告的
`front_door_failure_reasons`（每户型为 `front_door_skipped_reasons`）中记录原因。

室内门保持任务 035 的原始算法和候选排序：合法公共墙上的门中心始终先投影到墙线，
再夹紧并取整到最近的合法厘米区间。即使原始中心偏出公共段、距墙线很远，或夹紧
移动量大于 `--max-snap-m`，旧版能接入的门仍以相同位置接入，计入 `interior_direct_attached_count`。
这包含旧版本来就支持的 0.6 m 沿墙夹紧，不计为新增救回，也不添加 `snapped` / `snap_distance_m`。

`snapped` 只为“旧版会跳过、经新增沿墙平移后才接入”的门预留；距离口径为最终门中心
到原门中心在公共墙线上投影点的沿墙距离，不包含垂直距离或单纯厘米舍入。
当前 `interior_snapped_attached_count` 和 `interior_rescued_by_snap_count` 均为 0，
`interior_rescued_by_snap_reasons` 为 `{}`，新接入门不带这两个吸附标记。
几何拒绝项另按旧原因记入 `interior_snap_unrescuable_reasons`：

| 旧跳过原因 | 单靠沿墙平移不能解决的约束 |
| --- | --- |
| `no_shared_wall` | 两个已匹配房间没有重合的公共墙 |
| `orientation_mismatch` | 原门与公共墙方向不同，需旋转而非平移 |
| `shared_wall_too_short` | 公共段不足 `1.0 + 2 * margin_m`，平移不能增加墙长 |
| `no_centimetre_interval` | 满足宽度与 margin 的区间内不存在合法厘米起点 |
| `wall_line_not_centimetre` | 公共墙线不在厘米网格，沿墙平移不能改变墙线 |

默认 margin 为 0.1 m：共享段只要足够 1.2 m 且满足厘米网格要求，旧版就已能夹紧接入；
自定义更大 margin 时也保留该间距，不通过缩小 margin 把 `shared_wall_too_short` 算成救回。
提取、房间匹配、开敞/阳台/禁配、受保护门及去重等拒绝规则保持原有语义。
建壳时 `source == "rplan_png_front_door"` 的单房间外门会替换原生
`v14_3_public_exterior_entry`，保证最终只有一个入户门。新位置与未固定的程序窗冲突时，
程序窗保持原宽沿同一外墙平移；无可用位置则移除该程序窗，可能减少采光面积。
固定窗和 authored 窗保持其校验约束。非法外墙区间、非有限坐标、非法方向或非 1.0 m 门宽
会抛出 `ValueError`，与 authored 室内门的非法几何一样直接报错。
`build_native_shell_case.prepare` 只在连通性验证失败且含真实室内门时，
整批撤回真实室内门并从原生快照重新恢复其他 authored 开口；真实入户门和窗仍会保留。

入户门 ID 为 `door__entry__<room>`，`source` 为 `rplan_png_front_door`，
`source_center_offset_m` 记录最终门中心到原图中心的欧氏距离（不受室内门吸附上限约束）。
室内门 ID 为 `door__<a>__<b>`，`room_ids` 和 `room_types` 跟随 plan 的 `rooms`
遍历顺序，来源是生成器 `add_plan_topology` 的 `raw_adjs` / `ids` 构造逻辑。
门宽固定 1.0 m，门高、opening/head 高度固定 2.4 m（该模块 `DOOR_HEIGHT_M`
的默认值），sill 为 0。`source` 为 `rplan_png_interior_door`，
`rplan_door_evidence` 保留像素区间、包围盒、分量像素数、两侧实例/类别/采样点，
以及原始中心、投影中心和夹紧后中心。建壳会按房间对替换原生门；
未接入的房间对继续使用原生规则。

标准输出是汇总 JSON；可选 `--report` 另存逐 plan 的 `component_count`、
`attached_count`、`front_door_attached_count`、`front_door_skipped_reasons`、
`interior_direct_attached_count`、`interior_snapped_attached_count`、
`interior_rescued_by_snap_count`、`interior_rescued_by_snap_reasons`、
`interior_snap_unrescuable_reasons`、
`interior_skipped_reasons`、`real_door_count`、`real_door_ratio`、`status` 与
`components`，并汇总入户门失败原因、室内门直接/吸附/跳过原因以及各户型真实门占比。
新增救回和不可救回原因字典均以旧 skip 原因作为键、数量作为值，汇总与逐户型字段同名。
`attached_count` 只统计本次成功接入，`real_door_count` 包含保留的历史真实门；
`real_door_ratio` 为输出 `doors` 中真实入户门与室内门数量除以门总数（空列表为 0），
尚未建壳生成的程序门不在分母内。最近非公共房间回退记录为 `matched_by_nearest_fallback`。
`components` 按 PNG 分量扫描顺序最多记录前 50 项，
含提取阶段拒绝的分量；整户未提取图片时为空列表。每项包含：

- `component_index`（从 0 开始）、`interval_px`、`wall_line_px`、`bounds_px`、
  `center_px`、`wall_orientation` 与 `pixel_count`。
- `sides`：两侧的 `point_px`、`instance_id`、采样 `category`，以及匹配的
  `room_id`、`room_type`、`distance_m`；缺少采样侧为 `null`，未匹配的房间及距离为 `null`。
- `result`：`attached` 或 `skipped`；成功项有 `door_id`，拒绝项有 `skip_reason`。
  同一房间对有多个分量时，仅最终选中项为 `attached`，其他项为 `duplicate_room_pair`。

50 项上限仅影响明细展示，选门和汇总计数仍覆盖全部分量。
`extract_doors(path_or_rgba_array)` 返回有效分量列表；其 `component_count`、
`skipped_reasons`、`skipped_components` 属性记录提取阶段的拒绝项，
`components` 属性按扫描顺序保留所有分量。
将返回列表直接传给 `attach_doors` 可保留这些计数；两者均不修改输入。
测试包含合成例；有 `fixtures_rplan/` 时还会验证 54386、35289 的真实 PNG，缺少固定数据时跳过这些例：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover \
  -s tools/rplan_library -p 'test_rplan_doors.py' -v
```

缺少 NumPy 或 Pillow 时这组测试明确 skip。

## 其他入口

`build_full.sh` 保留原有 hall / nohall 两个变体，输出
`hall.converted.json`、`hall.screened.json` 和对应 `nohall.*`。
它的默认参数为目标面积 100、每多一个卧室额外增加 10 m²、balanced profile，
**与上面的 t100 级参数不同**，不应套用 t100 的统计数量。

```sh
bash tools/rplan_library/build_full.sh ../floorplan-libraries/hall-variants "$PWD"
# 可通过 PROFILE=wide 切换 profile；两个位置参数之后可继续传 converter 参数。
```

`patch_extra_bedroom_windows.py` 是给历史引擎补齐额外卧室开窗的独立补丁工具。
本仓库引擎已经包含对应支持，正常转换无需运行此补丁。该脚本默认只检查替换项，
显式 `--apply` 才会写文件并生成备份。

## 本地测试

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tools/rplan_library -p 'test_*.py' -v
```

测试不读取 `data.mat`，不需要 Blender、模型或全量库。额外卧室测试自动从本目录
定位开源包根目录，也可用 `RPLAN_TEST_TREE=../another-checkout` 指向另一份引擎；测试结束会
恢复环境变量、Python 搜索路径并清理临时目录。Shapely/NumPy 缺失时，只跳过
相关转换测试，比例、预检辅助函数和 shell 驱动测试仍然运行。
