# 环图的排布与核对

## R 双向成员弦图

先对照原图，分别判断名称、统计标记、刻度和标题的起排位置。短名称和长名称的尾端本来就不同。应比较靠近环带的一端。原图单排时，不能用双排规避字形相交。每个名称对应自己的格子，星号和 NS 各自对应本组。即使图中没有文字相撞，也要核对这两条起排线。

可用 label_bands 分别查看两图中灰色名称和深色组标记的起排距离。测量以各自环带半径为单位，允许成员数、分组数和椭圆比例不同。先确认采样位置和文字角色，再用 PDF 的 one_row_probe 核实实际外移量。未能测量时对照放大图判断，不推断原图应当有几行。实测与假设平移要分开记录。

试排保留全部标识、顺序、分组、颜色和统计规则。先检查实际绘制的字体、字距与格距，再检查环体占比、页边和印刷尺寸。如果重建输入更密且必须另用较大画幅，核对实际物理尺寸，说明适用的版面。用户指定尺寸时不可自行扩大。

试排时把各稿缩放到同一显示宽度，再逐项查看名称、来源标题、刻度和统计标记。较大的图幅会让固定字号在手册中显得更小。只有成员名称受格距限制时，应保持其余文字在等宽视图中的大小。检查完整标题和上标是否越界。

### 选择绘图接口

先核对每条边的来源、成员、方向和端点宽度。作者完整脚本与输入能直接运行时，先保留其方法和实现。只有部分输入、需要适配作者脚本时，将统计计算与绘图分开选择。保持作者的筛选、排序和权重规则。若每个成员归入若干来源且有正负方向，两组来源之间按方向组合分段，成员端等宽，优先用 configure_membership_chords 试排，再决定需要手写哪些差异。该后端支持按数据分配角度、固定对侧两种布局。定量流量不可以转换成简单成员关系。

若绘图脚本和出版图的字形、字色或标注排版有出入，依据出版图核对最终外观，依据实际调用和本次输入核对计算与映射。扇区表、双端宽度长表和方向矩阵同时存在时，用扇区标识逐行关联，检查每个成员在各来源的方向，包括没有连线的项。display_counts_from_matrix 表示两张表对展示子集的记录相符。扇区总量是上限，仍须另核全集和筛选。若已有手写后端，只在独立试排目录比较另一种实现。

### 将长表转为绘图输入

先用 settings 初始化绘图函数。source_keys 是简短的来源列名，标题和颜色按同一顺序填写。原函数的 cex 是相对字号，需根据设备和实际字形换算，再设置 item_pt、accent_pt、mark_pt、title_pt 和 tick_pt。单排名称可用 item_layout = "aligned_fit"。仅设置已确认含义的参数，其余沿用初值，在试排后逐项调整。

已有入选长表时，可再次调用 configure_membership_chords，只传 prepare_inputs。下面示例使用两个来源，短列名依次为 A 和 B。路径相对于当前任务的 _work。独立试排时另传 trial_only = true。

```json
{
  "prepare_inputs": {
    "table": "derived/selected.tsv", "display": "derived/visible.tsv",
    "item": "name", "source": "group", "direction": "sign",
    "source_levels": ["Group One", "Group Two"], "positive": "+", "negative": "-",
    "patterns": {"table": "derived/groups.tsv", "count": "observed", "mark": "label"}
  }
}
```

table 保留未展示的入选项。display 对每个展示项保留全部来源及方向。若展示条件仅为连接的来源数下限，可传 minimum_degree 代替 display。两者都传时会核对两份结果。每对成员和来源只能有一行。生成的 members.tsv 每行一个 item，其后是各来源列，值为 1、0 或 -1。totals.tsv 每个来源一行，三列分别为 source、positive 和 negative，按全集计数。

有分组标记时，patterns 表中每个方向组合一行，count 是该组的成员数。方向列默认按 source_levels 的原名读取。列名有变时，按同一顺序提供 patterns.columns。缺失方向默认读空字符串，可用 patterns.absent 明确其他写法。mark 指向实际显示的标记列。没有分组证据时省略 patterns。emphasis 只填写已应用所有条件的最终强调项，混合方向等排除条件须另核。表格核对不确认统计方法。来源端点和组内并列顺序需再按原调用核实，符合条件时另传 native_order。

### 保留原绘图函数，单独排环形文字

已有 circlize 图，且每个扇区居中标一个名称时，可用 write_job_file 在 plot.R 顶层嵌入下列函数。在所有扇区就绪后、circos.clear() 之前调用一次，替换原来逐个扇区写名称的循环。弦、轨道、统计符号和坐标轴沿用原来的绘制方法。先试排文字，再检查完整图。

```r
# @plotxy-include radial-labels
fit <- circos_label_row(sectors = sector_ids, labels = names_to_show,
                        track.index = label_track, y = label_y, pt = sizes,
                        face = faces, col = colors, family = item_font)
```

传入实际扇区标识及其对应的文字，y 为该轨道内的同一个纵坐标，字号用 pt。若原来用 cex，先按当前设备的 par("ps") 和缩放换算。函数按各格中点和纸面方向计算，允许横纵比例不同。使用 pdftools 测量相邻字形，仅在格内沿切线微调。fit 的 radius 是原图坐标的起排半径，page_theta 是纸面角度，tangent_pt 是微调距离。已有多个名称共用一格时，按真实锚点使用下方接口。

密集的单排名称优先在 cairo_pdf() 上试排，直接从矢量 PDF 生成高清 PNG。普通 pdf() 设备可能把小数磅字号取整，也可能将逐字绘制的名称拆成许多独立对象。相邻稿的实际字号和接触位置重复时，先检查字号下限、设备和字体替换。两种设备分别出图时，要核对两份结果。

circos_label_row 在 Cairo PDF 中默认给含拉丁字母的短标识符增加 0.03 em 字距，单个间隔最多增加 0.18 pt。常规 pdf() 默认整词绘制。tracking_em 控制同一名称里的字母间距，设为 0 恢复字体原有间距。space_pt 影响相邻名称之间的间隙。通用 radial_labels 默认沿用原字距。椭圆投影时两轴每单位对应的点数不同，逐字检查应沿纸面基线测量，同时检查翻转后朝向环带的一端。

看到 signed_label_styles 时，按方向、候选标记、最终强调标记和 PDF 实际字色分组核对。候选名单可能还要满足方向一致等条件。混合方向不能用行和的正负代替。inspected_paired_exclusions 仅说明已读源码中存在一对相反的排除条件，还要确认属于当前面板。若规则相同而重建数据改变了入选项，在手册中说明边界。若符合条件的项整组漏标或颜色反转，应修正映射后重绘。

基础 R 图也可直接传入角度。theta 与 circlize 一致，正右方为 0°，逆时针为正。若传入从上方顺时针量得的方位，用 90 减去方位角。半径沿用当前设备上的图形坐标，字号和间隔用 pt。仅排单圈文字且横纵比例不同的图可设 projected = TRUE，组标记另画。每个文件只需一行嵌入标记。

```r
# @plotxy-include radial-labels
# Draw the original tracks first. Pass one measured angle per visible item.
positions <- radial_labels(theta, labels, radius, pt, face = faces, col = colors,
                           group = group_id, mark = verified_marks, mark_pt = mark_size,
                           family = item_font, gap_pt = row_gap, mark_gap_pt = mark_gap)
# Keep the original tick lines. Place all their numbers in one call, then the titles.
ticks <- radial_labels(tick_angles, as.character(values), tick_radius, tick_size,
                       upright = FALSE, paired = FALSE)
heads <- radial_labels(heading_angles, headings, ticks$outer + pad_pt / ticks$pt_per_unit,
                       heading_size, upright = FALSE)
```

同一圈名称一次传入，起始半径为标量。字体、颜色、字号可按名称分别指定。分组和标注各与名称等长，组内同值，未检验时填空字符串。没有组标注时省略 group、mark。不同组可有相同标记。标注的 mark_pt、mark_face、mark_col 可各给一个值、每个名称一个值，或按分组名称提供有名向量。每组内样式须一致。函数在组内选锚点，按周围已经排好的名称放置标记。标记不能按原图星号倒填。标题可用普通字符串与 plotmath 表达式组成的列表。自动翻转只用于需要从外侧阅读的文字。统一朝外时设置 upright = FALSE。

circlize::circlize(x, y, ...)[, 1] 本身就是数学角，可直接用作 theta。只有以正上方为零点、顺时针增加的方位角需要转换。若 pdf_cell_allocation 中出现 angle_convention_probe，先检查名称是否多做或少做了一次换算。这个假设只用于定位问题。验收以重新导出后的实际文字方向为准。

在最终设备上按每个字串实测字号、字形和宽度。先辨认参考图的行数。radial_labels 默认使用同一圈，只有原图分排时才给 paired 传入 TRUE 或 FALSE。保留方位与原有数量。Cairo 可以使用已安装的窄体字族，普通 PDF 设备的字体范围较小。可先用 draw = FALSE 查看拟排坐标，检查 overflow_pt 是否为零。仍需检查所有标题是否可见、上标是否完整、每个刻度是否落在本段对应数值上，以及 PDF 实际笔画是否接触。

### 核对两端权重与分组

先辨认画布和环体各自的比例。原图的横纵半径比可从 reference_rim 或已核实裁剪范围的 rim_aspect_xy 查看。确认拟合的是同一圈，排除邻图、截断和缩略图失真后，按实际比例设置 body_aspect。正圆取 1。body_radius 是弦带水平半径相对画布短边的比例。坐标表保留投影前的角度，preview.sources.tsv 另记本次环体比例。整个图一起投影，字形保持原状。不要把数据组成导致的开口位移当作环体变形。

先确认来源弧宽的定义。若角度与来源总量、成员权重共用一个比例，设置正数 item_weight，每个成员的权重为其所有边在成员端的权重之和，以一个来源计数为单位。组内相邻来源和相邻成员的角间隙为 source_gap，分组之间用 group_gap。保留原始格间隔时可设 cell_gap 为 0，避免重复增加格内留白。只有来源区固定相对时使用 item_weight 为 0 的默认值，再设 positive_span 和 negative_span。不要从发表图反推权重。若各成员总权重不等，改用自定义布局。

改写加权脚本时，先从实际调用追到每条边两端的表达式。按不同连接数各取一个成员，把所有乘数、分母和单位代入后传入 settings.endpoint_examples。每项填写 degree（该成员的连接数）、source_width（单条边在来源端的宽度）、item_width（这条边在成员端的宽度）。工具按 degree × item_width / source_width 计算 item_weight。成员总宽度应相同，单条边的宽度可随连接数变化。若不同来源有不同计量单位、边不等分同一格或成员总宽度不同，需要按原方法单独实现。渲染后核对每种连接数对应的单边宽度，不能直接照填脚本中的基础宽度常数。

bearing 为从正上方顺时针量得的角度。settings.bearing_anchor 默认 center，指首组来源中心。作者固定首扇区起点时选 start，数学起始角先用 (90 - 起始角) %% 360 换算，数据变化时仍固定起点。加权模式先扣除全部间隙，将可用角度除以来源总量与全部成员权重之和得到每单位角宽。第二组中心由中间的成员数和组数共同决定，未必正好相对。核对 R 输出的中心方位与 preview.items.tsv、preview.links.tsv 中的角度。

分开核对起点、两个开口的中心角距和各自角宽。angular_allocation 的 residual_deg 只检验等节距条件下的中心角距，break_widths_deg 包含两个相邻空隙。即使中心和分组数完全吻合，来源区的宽度仍可能有误。先用当前总量、间隙和两端权重独立计算，再与实际输出核对。正确映射下由成员数量、组成或来源总量带来的变化单列为数据差异。倍率、方向、预留宽度用错或本次输入未被显示都需修正。不能从图像读数倒推统计值。

相邻扇区的计数轴各自从零开始。按每个扇区的实际总数和刻度间隔列出应有数值，逐一核对角度。上一段末端数字靠近下一段零点时，保持两条刻度线和数字各自的方位，沿半径错开。按错排后的最长数字为标题留白，不要为避让而删掉数字或反转刻度。

若 pdf_preflight 的 endpoint_allocation 含 declared_layout，检查本次输入按默认参数推算的来源弧与成员格有多少符合导出表。departure_from_180_deg 分列成员数和组数对两个中心偏移的贡献。若使用了覆盖配置，先核对实际参数。unlinked_space 单独记录可见连接之前和之后的留白，不能因为总数和总宽度正确就略过。原方法使用不可见自连接时，核实同一扇区内两个端点各占多少、落在可见弦束的哪一边。判断绘图差异要看作者的映射规则和当前画面。

按同一输入逐项核对。原始表、注释版本或队列差异会改变成员数与组数。拟合前后过滤、去重或聚合先后不一致属于计算方法差异，需按作者代码核实。保留同一批成员、方向和检验结果后，仍可检查来源端占位、成员端分配和叠绘次序。分别核对这三项，不能用连线总数吻合代替。

标题先使用同一基线。若长标题可能越界，按旋转后的字宽和上标高度量取页边余量，仅在邻近刻度与相邻标题留有空间时向内收。不要按名称、序号或某一固定角度写位置例外。字号与字重分开核验，普通字偏淡、粗体又过重时，先等宽比较深浅和笔画，再调整字形和中性色。整页矢量图仍需重新检查。

名称全部出现仍可能指错格子。排版前保存各成员的格中心角、所属分组和方向。名称逐格对应时，角度和起排线分别检查。先比较短名称与长名称靠近色带的一端，不能根据远端参差判为错排。需要跨越 0° 时先按扇区次序展开角度，勿用简单数值排序打乱首尾。给长标题和上标另留位置。标注锚点取自分组，不能随避让后的文字移到相邻组。首稿正式复核后，先在工作区对比同输入的候选排法，再重画选定的默认图并正式复核。

若 membership_coverage 有 angular_alignment，按导出格检查名称和组标注。只有 conditional_grid_alignment 时，核对是否符合每名一格、同组连续和名称顺序不变的条件。它对照当前 PDF 的文字方向与当前 PNG 的格子，遍历所有符合组边界的起点。best_rays_over_cells 表示计入一像素误差时最多可对准的数量。若 best_median_offset_deg 已超过 median_slot_step_deg，先从实际布局表核实。存在引线、特殊次序或图格误识别时只能作线索。不得根据分格数量或名称偏移修改统计输入。

新建紧凑型 R 包时可将 signed_membership 传入 scaffold_backend_case。也可在空骨架中调用 configure_membership_chords(settings=...) 初始化。两者均生成可独立运行的 main.R、plot.R、参数契约和依赖清单。按来源列顺序提供 source_keys、positive_titles、negative_titles、positive_colors、negative_colors。两个方向的标题与配色均按原列顺序填写，负向弧段由函数逆序排布。标题中花括号包住斜体词，脱字符后面是上标。自定义默认值可写入 defaults，也可后续用 configure_membership_chords(changes=...) 调整，工具同步更新 main.R 和契约。自定义了入口结构以后请直接同步维护两处。

输入 example_input/members.tsv 每行一个 item，后接各来源的短列名，取值为 1、0 或 -1。可选列 emphasis 为 0 或 1，mark 为有证据支持的分组标注，同一方向组合必须一致。没有检验结果时保持空白。可选的 example_input/totals.tsv 使用 source、positive、negative 三列记录各来源的已知正负总数。缺少该表时只按可见成员计数。坐标轴与端点均受真实计数约束。不能以省略数据、隐藏标签或移除图层换取合格。

emphasis 记录所有筛选条件执行完毕后的最终样式。候选名单还可能受方向、缺失状态或分组条件限制。若来源区分方向一致与方向混合，应检查每一项的非零方向，不能只看总和。请在 mark 中保存最终显示的文字，保留原始统计值和符号的对应关系，勿用修改检验结果的方式调整大小写。

首图前对照 members.tsv 表头、契约和绘图函数。若出现 unbound_style_candidates，标准接口缺少相应的可选列，另有一列取值形式相符。column_1based 从 1 开始计数。先回查该列的来源、适用对象和最终筛选条件，再决定是否生成 emphasis 或 mark。保留有用的原始字段，不能直接把候选名单当作最终强调名单。重绘后在 pdf_label_styles 中分别核对普通、正向、负向和混合方向的名称数，再对照原图检查颜色与字形。

来源全集大于展示子集时，按原逻辑核实可见弦线从轴上哪里开始。totals.tsv 可另列 positive_offset、negative_offset，填写首条可见边之前预留的来源计数，默认均为 0。仅在原方法居中放置时填入（来源总数 − 可见数）/ 2。不要把它再加进总数。preview.sources.tsv 记录各来源的起点、角宽和预留量。preview.links.tsv 中 source_start 与 target_start 是两端各自的局部坐标，带 deg 的列为实际分配的角度，fill 列为受填充比例控制的端点角度，link_drawn 指是否启用了弦线图层。可见性还需结合不透明度、遮挡和最终图检查。

弦线还要核对三个不同的顺序。成员格在圆周上的排布、每个格子内部各条弦线的端点先后、各条弦线叠绘的先后会分别改变效果。若有原始绘图库，可在本次任务的同一输入上导出端点表，逐项比较，尤其注意等宽边在排序后是否反转。只改透明度不能修复端点次序。能用统一优先级同时表达两端顺序时，可在 members.tsv 为每个来源增加 rank.来源列名。无连接填 0，其余用全表唯一的正整数，较小者在该端先占位。按原逻辑选择 link_order 的 rank 或 reverse_rank，控制叠绘先后。没有完整次序依据时省略所有优先级列，使用默认的环向次序。若两端需要互不相容的优先级，应保留作者算法。

若作者用 circlize 绘制长表，先按原来的列类型、因子水平与并列顺序还原最终传入的每一行。用于构造扇区的排序表、连线表和叠绘顺序要分别核实。对于来源端等宽、同一成员内部等分、正权重且按输入行序叠绘的情形，准备好 members.tsv 和 totals.tsv 后，在自定义 plot.R 之前可单独调用 configure_membership_chords(native_order=...)。试排时加 trial_only=true。

| 字段 | 取值依据 |
|---|---|
| table | 本任务 _work 下的可见连线长表，保留送入原绘图库的行序，省略自连接占位行 |
| item、source、direction | 长表中的成员、来源和方向列名 |
| source_levels | 按 source_keys 的列序逐项填写长表中的原始来源值 |
| source_row_order | 可选。原长表已按作者行序排列时用 as_supplied。已核实是按 ASCII 来源名升序合并的连续分块时可用 character_ascending，保留块内行序 |
| positive、negative | 长表中两个方向的原始取值，按字符串填写 |
| link_sort、link_decreasing | 取自目标绘图调用的两个逻辑值。默认字符串与逻辑真值可能产生不同结果 |
| padding | 全部可见用 none。若末尾追加 self.link 为 2 的不可见自连接且两端各占剩余计数一半，用 half_remainder_self |
| item_ties | 同组内保留矩阵行序用 members，按长表中首次出现用 first_edge，先按正负方向和来源水平稳定排序再取首次出现用 direction_then_source |

先对照三处顺序。轨道由来源列和绘图水平决定，弦的叠绘取决于最终送入绘图库的行序，同组成员可能按另一张宽表的行序排列。看到 input_order_review 时先核实原始列类型，工具尚未写入排序结果。若另有因子排序后再转宽表的步骤，核实该因子的水平和排序作用，单独决定 item_ties。单靠扇区位置不能验证弦的两端。

工具逐条核实可见关系后，由本机 circlize 计算端点，写入优先级、来源端留白和叠绘方式。再用 main.R 重绘，检查 PDF 和输出表。仅当方法适用且列序、排序类型及占位行已核实才使用。特殊顺序、定量流量或不兼容的两端次序应保留原生绘图逻辑。

也可在 _work 的 R 脚本中独立核验。下列接口的 edges 依次为来源、目标、来源端宽度、目标端宽度，包含占位行。两个排序参数取自实际调用。

```r
# @plotxy-include chord-endpoints
placement <- native_chord_order(edges, link.sort = sort_flags, link.decreasing = descending_flags)
```

函数调用安装的 circlize 计算各端点。用来源和目标联合匹配 placement$links，将 placement_rank 写入相应的 rank.来源列。leading_offsets 给出来源端首条可见连接之前的计数。核对 source_start 与 target_fraction，后者是成员格内的相对起点。原方法按输入行序叠绘时，使用 input_paint_order。若另设图层顺序、区间不可用同一优先级表示或各成员总权重不同，保留原生绘图逻辑。准备脚本留在工作区。

当 pdf_ribbons 有测量结果时，核对导出表中的两端坐标与 PDF 填充路径。默认颜色、不透明度和叠绘位置另列。局部覆盖配置可能与默认值不同，坐标过密时路径也可能无法区分。相符只能说明本次输出内部一致，仍需与作者的排序和权重方法对照，并查看遮挡。

先在工作区核对作者检验所需的背景、抽样方法、重复次数与阈值。如果发布了完整可用的独立重建背景，可按原定义重算并明确标注为独立统计。缺失某些作者中间文件与缺失全部可验证背景是两种不同情况。只有展示子集时不可替代检验背景。来源文件、计算过程、独立校验和各图层限制由调用方填写入契约和手册。手册沿用骨架。依赖清单根据实际代码校正，并独立记录 sessionInfo。正常运行 main.R 后根据返回的真实输出检查方向、色带、名称、每条边及原图标注。

该后端使用 R 的 Cairo PDF 设备和 pdftools。字号为物理点数，小数有效。核对设备实际匹配到的字体，使用可嵌入的兼容字体。默认以 aligned_fit 保留每个名称的格中心方位和共同的起排线。R 在临时测量页上记录相邻笔画的位置，在本格内微调切向字距。最终 PDF 文字可编辑。密集图还要核对每个方向组合的 mark、每一个来源的刻度和 PDF 的文字数量，笔画检查覆盖不足时不能把零次命中当作已排除接触。修改参数后重新运行入口。

先将输入和输出关系表按成员、来源和方向逐项对齐，再看 PDF 名称及图上标注。出现 membership_coverage 时，names_matched_in_pdf 只统计整段匹配的名称。mark_counts_agree 只比较符号及其次数。两者均不能证明文字可见或分组位置正确。沿上、右、下、左四个方向检查局部字高、线条粗细、色带与刻度间距。刻度压住色带时，文字之间仍可能零相交。若 PNG 的细线呈点状，先与相同显示宽度的矢量 PDF 对照，检查绘图设备及栅格化精度，再决定是否需要调整透明度。

### 区分数据变化与排版偏移

若 ring_geometry 中有 equal_width_ink，先在等宽局部图确认开口处长条笔画和外侧灰色片段分别对应哪类文字。切向高度反映字高，径向宽度受字体宽窄影响。墨色密度还受颜色、压缩和具体字符影响。两图的格距不同，不能只凭外圈更拥挤就缩小字号。分别核对字形、字高、墨色、起排位置和实际字距。

检查两侧是否共用同一组间距。若 PDF 检出两套稳定的间距，group_gap_by_side_deg 按最靠近正上方的开口起顺时针列出实测值。unequal_spacing_term_deg 表示保持间距总和不变时，两侧分别设置间距相对统一设置产生的额外角度。按原方法确认这种排版是否有依据。原方法规定等距时，即使开口没有正对也应保持等距。

按当前输入重算一次组大小、间隙、起始方位和可见连接两端的宽度。重建数据与论文不同，会改变组数、弧宽、中心角距和叠色密度。若按相同规则能复算这些差异，单独说明数据来源和影响。不要调整筛选阈值、标注值或旋转某个扇区来消除差异。发现实际排序、分组、因子水平或权重不同，再按源代码核对。特别注意稳定排序保留的并列次序，额外按名称排序会改变图形。

文字核对分三步。先查独立绘制的整段名称，再查名称与所属格的关系，最后核对文字相交、笔画接触和裁切。names_matched_in_paint_runs 记录独立文字绘制，names_matched_in_pdf 记录提取到的整行。相邻文字可能合并，斜体和上标也可能拆开。二者都不能单独证明可读性。位置以本稿导出的格子和每个名称自身的角度为准。

没有导出角度时，pdf_cell_allocation 可从 PDF 实测整圈格子。radial_occupancy 统计有任意名称基线指向的格数，含坐标舍入余量。该值只是可对应数量的上限。若有引线、共享名称或切向文字，另外检查标注规则。若原图逐格径向标注，保留每格的方位和原图的行数。局部试排不得仅凭碰撞减少而采用指向邻格的方案。

### 已有实现的对照试排

空骨架直接用 configure_membership_chords(settings=...) 建立正式入口，在同一处重绘和核对。已有绘图代码时，先核对源数据能否表达为有方向的成员关系。若当前排布反复挤压文字、隐藏大量名称或需要验证另一种布局，可设置 trial_only=true 和 settings。工具在本次任务的 _work/membership_trial/package 下生成一份独立的空绘图后端。后续调参同时传 trial_only=true 和 changes。原有代码、数据、图和验收记录都保持不变。

完成试排后先看与原图的对照和 trial_pdf_preflight。正式入口仍是空骨架时，可单独传 adopt_trial=true，按本次试排参数重新生成绘图函数，并接收没有冲突的两张输入表。保留正式包来源和标识，核对其他表的用途。不迁移试排图、手改代码或验收记录。重新执行正式 main.R 并独立复核。

原图单排时，先用 aligned_fit 比较普通字和强调字的笔画，再按需比较 aligned_fit_narrow 或固定格中心的 aligned。成员名各自贴近最外侧色带，组标记沿另一条共同起排线放置。只有原图采用多排时才使用 packed、paired 和对应的窄体版本。核对字号、字宽、字重和相邻笔画。保留每个名称、图体占比和扇区分配。若等宽后仍有差异，分别说明文字可读性和数据密度的影响。

若试算给出 disjoint_baseline_pairs，这是把文字移至精确共同基线后互不共享名称的笔画接触对数。每对中至少一个名称需离开该位置，前提是方位与字形不变。不能把它当作实图冲突、必须移到第二排的数量，或每个名称应当外移的距离。

来源标题越界时，先分清长标题、上标和局部刻度所占的空间。title_face 的 1 至 4 分别表示常规、粗体、斜体和粗斜体，5 至 8 表示相同样式的 Liberation Sans Narrow。标题与成员名可以分别试用窄体。保持页面、角度和字号，核实实际字宽、字重及标题与相邻刻度和名称的距离。改过页面比例或文字后，旧的试排结果不再证明新设置能排下。完整重绘后复查所有图层。

比较时将图形问题和数据差异分开。内侧弦线边界和外圈边界都能可靠拟合时，body_radius 对应前者的水平半径除以页面短边。外圈还包含灰格、方向轨和间隙。错排量用当前名称笔画内缘距本格基线的第 90 百分位数比较。one_row_probe 与 quarter_inset_contact_pairs 分别试算完全对齐、把超过 1 pt 的外移量缩短四分之一时的笔画接触。两者均为假设试算，不能记为当前图上的重叠，也不能证明现有排版最优。若完整复核后有局部试排结果，优先实画检验可读、位移较小的候选，再考虑定制代码。试排采用内置函数，不含本地排字改动，最终必须复核全图。

用同一份已核验的观测值生成试排输入，再运行该目录的 main.R。先核对名称、方向、分组、计数、每条边及其两端宽度，再对照 PDF 检查文字覆盖率、方位、字形、标注与裁切。compare_label_layouts 只比较可测的文字排版。保留哪个布局由全图和科学含义共同决定。采用试排结果时，在正式目录同步相应输入、代码、依赖和契约，保留完整的来源依据及必要的计算说明，清理不再使用的表，重新绘图和正式复核。试排图不能直接用于交付。

### 检验有方向的集合交集

大批量抽样前，先用原循环计时。保留已经核实的拟合表、来源顺序和完整抽样总体。在脚本中分开执行拟合、抽样和绘图，单步超时后不必重做前面的计算。

原方法用 R 按行等概率无放回抽样、同名成员按来源内出现序号相配时，可以在 `_work` 下的 R 准备脚本中单独写一行 `# @plotxy-include signed-draws`。调用 `signed_draw_counts(pools, sizes, patterns, draws, sampling)`。参数含义如下。

| 参数 | 要求 |
| --- | --- |
| `pools` | 具名列表，每个来源一个字符向量。保留原顺序和重复项，先按作者规则处理缺失名称和去重 |
| `sizes` | 矩阵，行名与来源同序。两列名为 `positive` 和 `negative`，列顺序决定抽样和重复命中的顺序 |
| `patterns` | 数值矩阵，来源列与列表同序。每行一种方向组合，用 1、−1、0 表示正向、负向、未入选 |
| `draws` | 本批轮数。函数返回每轮各组合的计数，含零次命中 |
| `sampling` | `"separate"` 分别抽取两个方向。`"disjoint"` 一次抽取后按列分配，同一行不能重复入选 |

函数不设置种子，也不计算概率。先核对 R 版本、随机数生成器和抽样顺序。用相同种子分别运行原方法和计数函数，逐轮比较小批结果，再从初始种子开始正式计算。连续分批时只在第一批开始前设种子。核实计数的合并方式、未出现组合、尾部、相等值、分母和符号分界。加权、有放回、分层配对或其他同名处理规则应使用相应方法。

如果上游给出了各来源的完整候选总体，且抽样单位为不重复的成员，可用 randomize_membership_patterns 检查按来源固定入选数的随机化分布。输入为本任务 _work 中的 TSV，首列 item 唯一，其后每个来源一列。1 和 -1 分别表示两个方向入选，0 表示有资格但未入选，NA 表示不属于该来源总体。缺测不可填成 0。记录ID 映射、排除项、总体依据和各来源的边际数。工具只检查表结构，不能证明总体完整。

按方法选择 disjoint（同一来源内正负集合互斥）或 independent_rows（两方向分别无放回抽样，重复命中按出现次序另起一行）。明确最少来源数、种子和置换次数。输出表中 observed 是方向组合的实际计数，null_sum 是模拟计数总和，null_nonzero、null_greater、null_equal 分别记录模拟值非零、严格大于实测值、等于实测值的次数。核对原方法的尾部、相等处理、分母、未出现组合、校正和标注分界。结果只代表当前公开数据及所选随机生成器下的独立计算，不能代替作者结果。原方法不匹配时按原方法编程计算或明确缺失。

### 单独嵌入布局函数

先核对作者的最终函数调用。若需要在自有代码中单独嵌入布局和基础绘图函数，可使用随 Skill 提供的 circlize 函数。需要同时管理密集文字、统计标注和可调参数时优先使用上面的完整绘图接口。

在 write_job_file 写入的 R 代码单独一行放入下方标记，工具会把两段函数源码直接嵌入该位置。先在 _work 试排，确认后将标记放在 plot.R 的函数定义前。无需额外脚本或运行时 Skill。若文件已经展开，直接用其中的函数。

```r
# @plotxy-include signed-chords
# x 的行名是显示标签，列名是比较组。数据先核实并转成有名称的数值矩阵。
layout <- signed_chord_layout(x, source_degrees = c(30, 30), group_gap = 1)
draw_signed_chords(layout, palette, titles, highlights, links = FALSE,
                   radius = 0.32, label_rows = 1L, label_pt = 7, title_pt = 11)
```

以上数字只是试排起点。x 的每个元素只能是 1、−1、0。0 仅表示不显示连线，未知方向不能自行补为上调或下调。先按来源规则完成筛选。palette 和 titles 依次放所有正向组、所有负向组，顺序均与列名一致，titles 可用表达式列表。highlights 是有根据的行名向量。默认按方向和从正到非正分两侧，第二组来源逆序。仅适用于两侧都有成员的矩阵。布局返回 sectors、items 和 edge，核对所有行的标签、端点、边数和两端宽度。不要按环上格数删数据。

source_degrees 控制两块来源区各自的显示角宽，bearing 是第一块的中心方位，正上方为 0 度，顺时针增加。source_totals 仅接受顺序和配色相同且有依据的全集计数，省略时使用展示的边数。origin_fraction 默认 1；仅在缺少全集、需要明确标记为示意布局时才可调整端点占用比例。此时只显示真实可见连接数，禁止推算刻度或显著性。transparency 范围为 0 到 1。

先在与最终相同的画布上用 links = FALSE 输出文字、色带和刻度，核对 PDF 后改为 TRUE 画弦线。不要把试排图当成成品评审。radius 按短边占比设置弦体半径。track_width、track_gap、grid_width、grid_gap、label_gap 为相对弦体半径。仅当原图明确分排时可选 label_rows = 2L，并用 row_gap_pt 调整间距。检查文字框后还要检查 radial_capacity.ink，未测量不能解释为零。不要以减少字号、删去标签或缩小图体换取通过。

## 先核验图层，再决定角度

在写绘图函数前，单独核对原图裁片。记录中心、半径占短边的比例、环带的内外顺序、两个非对称锚点、主要开口与色带方位。图像方位角从上方起算，顺时针增加。数学极角为 `(90 - bearing) %% 360`。首扇区的起点、中心、色带缺口的中心各有含义。先看最外侧文字是否完整，再定画布，勿把相邻分面留下的空白当作图内间距。

按作者最终调用和辅助函数逐项核对单位、筛选、排序、组间隙、扇区数、边数及两端总量。相邻面板的矩阵可能用了另一套阈值。把可见格数和分组当作交叉核验线索。若与输入明显不符，先追查原因。不能为了凑格数删行、补名、随机抽样或用邻图的标签替换作者结果。缺少输入且任务允许测量出版图时，优先从同版矢量 PDF 读取可核实的标注和分组，记录图层来源、精度及未恢复项。保留未知项，不能倒推检验或样本。

弦图要分别核对端点权重，有些轴表示全集，但可见边只表示交集。沿作者代码查有没有不可见边、自连接、固定刻度或预留角度。双端都计宽的自连接若用于补足已知差额，每端只分配差额的一半。缺少总量时不能把宽度估计标为精确计数。先在工作区输出有序扇区的小表，核对每段起止角和刻度范围，再渲染昂贵的连线。避免依赖字符自动排序。

## 按需测量环带

先检查环内是否真的有弦线。若端点存在但连线消失，打印最终的边数、权重范围、可见性、颜色和透明度。核对每个绘图库的单位。R 的 `circlize::chordDiagram` 使用 0 到 1 的 `transparency`，0 为不透明，1 为全透明，百分数应先除以 100。已有颜色通道也可能带透明度。检查裁区、图层遮挡和边的绘制顺序。先确认连线和轨道，再试排标签。

先用 `read_local_file` 查看本次下载的整张图。把原图裁片单独写入 `figure_ref/original_figure.png`，在下一轮确认方向和边界。不要把字符画当作原图。

只有本次任务明确允许按出版图层近似重绘时，才用 `measure_published_panel` 从原始文件读取可解释的图层。裁区要覆盖完整一圈。若多条剖面一致，`ring_cells.tsv` 会列出每格的起点、中心和终点。跨正上方的区间终点可能小于起点。测出各环带中线相对外环的半径，作为 `ring_tracks` 再次传入。按 `cell_index` 连接 `ring_samples.tsv`，检查颜色、组内一致性和图例。小幅改变半径后复核，若读数变化，回查是否压到边缘、间隙或邻带。分隔线、色样和位置都不能确定标签身份或显著性。单元数据要有明确含义，不能把采样像素表交付为绘图输入。

## 按实际字号试排

区分同一名称内的字母间距与相邻名称的间距。有向成员图用 `name_tracking` 给拉丁字母和数字组成的标识符略加字距，普通字与强调字采用同一规则。按字号的 3% 计算，最大 0.18 pt。标题、刻度和组合标注沿用字体本身的间距。多词、组合字符和其他文字由字体整词排版。不要在输入名称中插入空格。

`item_space_pt` 控制相邻名称间的切向留白。修改词内字距时，试排和正式绘制要使用同一字宽与步长。检查左右半圈的内端、长名称和相邻标记，确认 PDF 中仍能读出完整名称。

比较普通名称时，同时看等宽显示下的笔画高度、字色和相邻格距。重建数据较密时可用 outer_spacing 判断笔画高度的变化是否接近格距的变化。仍须放大检查单字能否辨认、是否触碰、能否对应到正确格位。标题、刻度和统计标记独立核对，不应随普通名称一起缩小。

正式评审返回 layout_proofs 时，先比较候选的行数、画幅和字宽。符合出版图及目标尺寸时，优先用 configure_membership_chords 的 changes 原样试用候选，运行 main.R 重画，再核对完整图。局部试排省略弦线及自定义文字代码。只有整图复核仍有具体问题时，再修改对应函数。

分别处理长标题、轴刻度、外围短标签及显著性。轴标题按原图拆行、保留上下标，旋转前检查朝向。确认普通字和强调字的字形和字号。把所有长度换算到同一物理单位。相邻标签在内缘的距离约为半径乘以角差的弧度值，低于字高时，统一微移或整体旋转无法解决拥挤。先检查可用弧长和原图是否为单排。若原图单排，保留同一圈并比较实际笔画。只有原图采用多排时才在固定角度上交错半径。

下方 R 函数只用于原图允许多排的径向文字，输入角度为度数，长度为 pt。它固定所有角度并返回与输入同序的内缘半径。用最终设备的 `strwidth(..., units = "inches") * 72` 和字形高度计算尺寸，斜体和上下标要预留余量。宽度沿半径，高度沿切向。单行能排下时半径保持不变。若给定外缘不够，检查超出量并调整布局，不能静默截断。Python 可按相同的区间避让方法用实际 renderer 的文字包围盒计算。

`outer_pt` 可按每个方向给出不同的上限。若圆心到四边的距离分别为左、右、上、下，按水平距离除以该方向余弦的绝对值，垂直距离除以正弦的绝对值，取两者较小值并扣除余量。检查画图区内部裁切以及标题、刻度占用的空间。角度使用数学极角时，正弦为正指向上方。

R 设备的 `strheight` 可能只返回大写字高。对含下伸部的拉丁字母要计算基线两侧的实际距离。没有逐字字形度量时，Helvetica 斜体可从 `strheight` 加 `0.4 * 字号` 的对称包围高度起试，仅对含 `[gjpqy]` 的词增加这部分余量。再按字体和导出结果校准。用 PDF 复核 `radial_capacity.ink` 和 `internal_clip_warnings`。没有可用测量时查看放大的字形，不可直接判为无冲突。

```r
place_radial_labels <- function(angle_deg, width_pt, height_pt, inner_pt,
                                outer_pt = Inf, gap_pt = 0.6) {
  n <- length(angle_deg)
  stopifnot(n > 0L, n <= 5000L, length(width_pt) == n, length(height_pt) == n,
            length(inner_pt) == 1L, length(outer_pt) %in% c(1L, n), length(gap_pt) == 1L,
            all(is.finite(c(angle_deg, width_pt, height_pt, inner_pt, gap_pt))),
            inner_pt > 0, all(outer_pt > inner_pt), gap_pt >= 0,
            all(width_pt > 0), all(height_pt > 0))
  a <- angle_deg %% 360 * pi / 180
  half <- atan2((height_pt + gap_pt) / 2, inner_pt)
  # 邻居跨越 0 度时仍按较短的角差判断。
  idx <- order(a)
  starts <- which.max(diff(c(a[idx], a[idx[1L]] + 2 * pi)))
  idx <- idx[(starts + seq_len(n) - 1L) %% n + 1L]
  # 角区间互不相交的部分可分别择优，避免单个长标签改变整圈位置。
  unwrapped <- cumsum(c(0, diff(a[idx]) %% (2 * pi)))
  left <- unwrapped - half[idx]
  right <- unwrapped + half[idx]
  components <- rep(1L, n)
  if (n > 1L && max(right) - min(left) < 2 * pi) {
    components[idx] <- cumsum(c(1L, cummax(right)[-n] < rev(cummin(rev(left)))[-1L]))
  }
  fit <- function(sequence) {
    r <- rep(NA_real_, n)
    for (i in sequence) {
      delta <- abs(a - a[i])
      near <- which(!is.na(r) & pmin(delta, 2 * pi - delta) < half + half[i])
      base <- inner_pt
      for (j in near[order(r[near])]) {
        if (base + width_pt[i] + gap_pt <= r[j]) break
        # 径向错开后，可用的环向间距也会增加。
        occupied <- atan2((height_pt[j] + gap_pt) / 2, r[j])
        free <- min(delta[j], 2 * pi - delta[j]) - occupied
        if (free > 0) {
          clear_at <- (height_pt[i] + gap_pt) / (2 * tan(free))
          if (clear_at <= r[j] + width_pt[j] + gap_pt) {
            base <- max(base, clear_at)
            next
          }
        }
        base <- max(base, r[j] + width_pt[j] + gap_pt)
      }
      r[i] <- base
    }
    r
  }
  limit <- rep_len(outer_pt, n)
  plans <- lapply(list(idx, rev(idx), order(-width_pt, a), order(-height_pt, -width_pt),
                       order(limit - width_pt, -height_pt), order(-height_pt, a)), fit)
  # 有越界时在每组内优先放置受限标签，限定迭代次数。
  priority <- idx
  groups <- split(seq_len(n), components)
  for (attempt in seq_len(6L)) {
    worst <- unlist(lapply(groups, function(g) {
      overflow <- vapply(plans, function(r) max(r[g] + width_pt[g] - limit[g]), numeric(1))
      if (min(overflow) <= 0) return(integer())
      chosen <- plans[[which.min(overflow)]]
      g[which.max(chosen[g] + width_pt[g] - limit[g])]
    }))
    if (!length(worst)) break
    priority <- c(worst, setdiff(priority, worst))
    plans <- c(plans, list(fit(priority), fit(c(worst, setdiff(rev(idx), worst)))))
  }
  result <- numeric(n)
  for (g in groups) {
    score <- vapply(plans, function(r) {
      edge <- r[g] + width_pt[g]
      c(max(0, edge - limit[g]), max(edge), sum(r[g]))
    }, numeric(3))
    best <- order(score[1, ], score[2, ], score[3, ])[1L]
    result[g] <- plans[[best]][g]
  }
  list(radius_pt = result, required_outer_pt = max(result + width_pt),
       overflow_pt = max(0, result + width_pt - limit))
}
```

先用相同画布单绘文字与刻度，在工作区核对角度、上下两端外缘和画图区内部裁切。用 `compare_label_layouts` 比较同一套文字，确认没有删名或缩小字号，再将函数放进交付的 `plot.R`。不要依赖工作区文件。用 circlize 时按单元真实径长换算 y 值，清理环图状态后再关闭设备。耗时的默认图与各次参数回放分开运行。最终 PDF、PNG 和参考图仍须一起通过正式复核。

## 耗时的 R 图

先独立运行一次默认入口，检查 PDF 和 PNG。需要同时导出两种格式时，可在同一 R 进程内记录绘图操作，向等尺寸的 PNG 设备回放一次。以下示例的 `draw()` 绘制一页，负责在返回前清理 circlize 状态，不负责开关设备。每种配置都需重新计算。不要把记录对象写进交付目录。

```r
render_pair <- function(draw, pdf_file, png_file, width_in, height_in, dpi) {
  grDevices::pdf(pdf_file, width = width_in, height = height_in, useDingbats = FALSE)
  drawing <- tryCatch({
    grDevices::dev.control(displaylist = "enable")
    draw()
    grDevices::recordPlot()
  }, finally = grDevices::dev.off())
  grDevices::png(png_file, width = width_in, height = height_in, units = "in", res = dpi)
  tryCatch(grDevices::replayPlot(drawing), finally = grDevices::dev.off())
  invisible(NULL)
}
```

将相同背景色、字体和字号传到两个设备。用同参数独立绘出的 PNG 核对字形、颜色和尺寸。设备相关的布局可能变化，无法接受时分别绘制。两种方式都要用干净副本确认 main 与空配置的输出一致。
