# 批量采集


采集工具只编排 `scene_workflow.py` 的公开阶段，并把每个 case 的临时目录、日志和状态文件隔离到自己的日志目录。外部数据路径全部写在 host 配置中，配置值支持 `${VAR}` 展开。

配置至少包含 `blender`、`rootfs`、`runtime_template`、`collision_frame_mappings`、`prepared_asset_pool`、`supplemental_prepared_pool`、`prepared_cache`、`retrieval_index`、`appearance_index`、`attribute_release`、`mdl_sdk_root`、`mdl_sdk_python`、`material_artifact_index`、`artifact_cache_root`、`digest_cache`，以及 `library` 或兼容别名 `rplan_seeds` 之一。`asset_library_root`、`review_python`、`review_site`、`residential_profile`、`audit_time_budget_s`、`presentation_deadline_s`、`presentation_views`、`audit_render`、`audit_sample_rate`、`render_parallel` 和 `environment` 可选；后者只追加显式环境覆盖。`presentation_views` 默认是 `diagnostic_top,diagnostic_living_human_view`；设为空列表或 `null` 渲染全部视角，若户型没有客厅人眼视角则回退到第一个可用的 `*_human_view`。`audit_render` 默认关闭；`audit_sample_rate` 默认 `0`，按 `case_id` 的稳定 SHA-256 哈希抽检，`audit_render=true` 时始终执行审计渲染。`render_parallel` 默认开启。可从 `host_config.example.json` 复制并设置变量。

`library` 是户型库 JSON，`rplan_seeds` 是兼容别名；户型选择使用 `--library` > `library` > `rplan_seeds`。`library` 与 `rplan_seeds` 同时配置时必须指向同一个文件，否则拒绝启动。`asset_library_root` 才是可选的资产库根目录，设置后才导出 `RHG_LIBRARY_ROOT`；未设置时由 runtime template 的 `library_root` 提供资产库路径。

build-shell 完成后会读取 `layout/fullhome_asset_v16_000/composition_manifest.runtime.json`。单户型库的 `plan_id` 不一致会以 `floorplan_mismatch` 失败；多户型库的实际 `plan_id` 会记录到 `worker_meta.json`。该文件同时记录户型库的实际路径和 SHA-256，数据包的 `rp1_scene_info.json` 也会保留这份 `floorplan_library` 信息。

单例运行：

```bash
python3 tools/collection/collect_one.py \
  --config tools/collection/host_config.json \
  --case-id case_000001 --seed 1 \
  --dataset ../robohome-data --log-root ../robohome-logs \
  --cpus 0-15 --gpu 0
```

`--dry-run` 只写 `<log-root>/<case>/dry_run_commands.txt`，用于审核展开后的命令，不创建生成 case。

配置项 `description` 可覆盖传给 `build-shell --description` 的描述；未配置时使用通用默认句 `生成完整住宅场景。`，不对户型房间类型或卧室数量提出显式要求。build-shell 完成后，采集器仍会按选中户型的实际房间改写 `scene_input.json` 描述。

渲染时间预算可在主机配置中覆盖：`audit_time_budget_s` 控制审计渲染，GPU 默认 `900` 秒、CPU 默认 `1800` 秒；`presentation_deadline_s` 控制 `scene_workflow.py render --deadline-s`，默认 `900` 秒。两个渲染默认并行运行，`render_parallel=false` 时按原顺序串行运行。默认发布级命令带有 `--views diagnostic_top,diagnostic_living_human_view`；`presentation_views=[]` 或 `null` 时省略该参数并渲染全部视角。未抽中的审计渲染会跳过，`render_audit.rc` 写入 `skipped`，`SUCCESS.json` 的 `render_audit_rc` 为 `null`，跳过不计失败。解析后的渲染配置、抽检结果和实际视角会写入 `worker_meta.json` 与发布级 `render_summary.json`，并出现在 dry-run 命令中。

队列运行：

```bash
python3 tools/collection/collection_queue.py \
  --config tools/collection/host_config.json \
  --dataset ../robohome-data --log-root ../robohome-logs \
  --seed-base 1000 --slots 'gpu0:0-15:0:;gpu1:16-31:1:'
```

槽位格式为 `slot:cpus:gpu:case`，第四段可以留空；`-`、`idle` 和 `none` 也表示空闲槽位。队列重启时以本次命令的 `--slots` 为准，按槽位名恢复仍在运行的 case，并继续使用已保存的 `next_index`、`launched` 和 `completed`。若日志已经有 `SUCCESS.json` 或 `FAILED`，队列会在重启后收敛到对应终态；没有对应 worker 进程且没有终态日志的 case 会写入 `ORPHANED.json` 并释放槽位。

### 磁盘保护与运行目录保留

主机配置 `min_free_gb` 默认 `30`，按 GiB（`1024^3` 字节）检查 `<tree>/src/engine/runs` 和日志根各自所在文件系统的可用空间；目录尚不存在时检查最近的已存在父目录。该值须为非负有限数，`0` 表示不设空间下限。队列参数 `--min-free-gb` 可覆盖配置，并将相同阈值传给 worker；单独运行 `collect_one.py` 也可用该参数覆盖。

队列每次启动新任务前检查空间，不足时仅记录一次等待日志，不分配编号、不增加 `launched`，按 `--interval` 周期重查；恢复后自动补槽。worker 也在创建运行目录和执行任何阶段前预检，不足时写 `FAILED` 内容 `insufficient_disk` 并返回 `7`。若文件系统已经完全写满导致标记无法落盘，仍返回 `7` 并向标准错误记录原因。`--dry-run` 保持只生成命令清单，不进行磁盘预检或运行目录清理。

队列按观察到的终态顺序累计连续启动失败：启动后 `120` 秒内失败，或 `FAILED` 内容为 `insufficient_disk`，均计入；成功、较慢失败或孤儿终态会重置计数。`--launch-failure-streak` 默认 `8`；触发后暂停补槽 `--launch-failure-cooldown-s` 秒（默认 `600`，即十分钟），记录原因，继续监测已有任务，冷却结束后自动恢复。暂停期间不消耗编号，也不会因熔断退出。旧 `queue_state.json` 无需迁移；新 worker 的启动时间额外写在 `queue_meta.json`，重启后可用于快速失败判定，旧任务缺少时间时仅以明确的低磁盘标记判定。状态文件使用临时文件原子替换；磁盘写入失败会记录警告并重试状态保存，不中断磁盘等待或熔断。

`run_dir_retention` 控制本套运行目录的终态处理：

| 配置值 | 成功 | 失败 |
| --- | --- | --- |
| `compress`（默认） | 压缩并删除原目录 | 压缩并删除原目录 |
| `keep` | 保留目录 | 保留目录 |
| `delete_on_success` | 直接删除目录 | 压缩并删除原目录 |

压缩使用系统 `tar` 与 `zstd -T4 -3`，不需要新增 Python 依赖。成功路径在 `PACKAGE_SUCCESS` 写出且后续渲染结束后统一收尾，避免删除渲染仍在读取的文件；失败路径也统一收尾。先在 runs 下写唯一临时文件，经 `zstd -t` 校验后改名为 `<case_id>.tar.zst`，最后才删除原目录。压缩或校验失败保留原目录并清理临时文件，详情写入 `<log-root>/<case>/run_dir_retention.log`；日志无法写入时回退到标准错误。系统缺少 zstd 时压缩策略退化为保留目录，每个 worker 进程只警告一次；`delete_on_success` 的成功删除不需要 zstd。目录处理失败不改变本套采集的成功或失败结果。

输出目录中，`<log-root>/<case>/` 保存阶段日志、`.started`、`.finished`、`.rc`、`worker_meta.json` 和最终状态；生成 case 位于仓库 `src/engine/runs/<case>`，数据集包位于 `dataset/<area-bin>/<scene-id>`。包目录下的 `renders/audit/` 是审计渲染，`renders/presentation/` 是发布级渲染。

审计渲染只读取已保存场景，渲染过程中的对象和材质修改留在 Blender 内存中，所有产物写入独立的 `renders/audit/`，并由审计脚本前后校验场景目录未变化。返回码：`0` 成功；`1` build-shell 或规范化失败；`2` prepare 失败或配置/I/O 错误；`3` execute 失败；`4` 没有可发布场景；`5` 打包失败；`6` 任一实际运行的渲染失败；`7` 磁盘预检空间不足。失败会写 `FAILED`，渲染失败还会写 `RENDER_FAILED.json` 和 `RENDER_FAILED`。
