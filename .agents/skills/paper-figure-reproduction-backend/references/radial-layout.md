# 环图的排布与核对

## 先核验图层，再决定角度

在写绘图函数前，单独核对原图裁片。记录中心、半径占短边的比例、环带的内外顺序、两个非对称锚点、主要开口与色带方位。图像方位角从上方起算，顺时针增加。数学极角为 `(90 - bearing) %% 360`。首扇区的起点、中心、色带缺口的中心各有含义。先看最外侧文字是否完整，再定画布，勿把相邻分面留下的空白当作图内间距。

按作者最终调用和辅助函数逐项核对单位、筛选、排序、组间隙、扇区数、边数及两端总量。相邻面板的矩阵可能用了另一套阈值。把可见格数和分组当作交叉核验线索。若与输入明显不符，先追查原因。不能为了凑格数删行、补名、随机抽样或用邻图的标签替换作者结果。缺少输入且任务允许测量出版图时，优先从同版矢量 PDF 读取可核实的标注和分组，记录图层来源、精度及未恢复项。保留未知项，不能倒推检验或样本。

弦图要分别核对端点权重，有些轴表示全集，但可见边只表示交集。沿作者代码查有没有不可见边、自连接、固定刻度或预留角度。双端都计宽的自连接若用于补足已知差额，每端只分配差额的一半。缺少总量时不能把宽度估计标为精确计数。先在工作区输出有序扇区的小表，核对每段起止角和刻度范围，再渲染昂贵的连线。避免依赖字符自动排序。

## 按实际字号试排

分别处理长标题、轴刻度、外围短标签及显著性。轴标题按原图拆行、保留上下标，旋转前检查朝向。确认普通字和强调字的字形和字号。把所有长度换算到同一物理单位。相邻标签在内缘的距离约为半径乘以角差的弧度值，低于字高时，统一微移或整体旋转无法解决拥挤。先检查可用弧长和原图是否为单排。只有必要时才在固定角度上交错半径，保持标签与对应扇区对齐。

下方 R 函数用于径向文字，输入角度为度数，长度为 pt。它固定所有角度并返回与输入同序的内缘半径。用最终设备的 `strwidth(..., units = "inches") * 72` 和字形高度计算尺寸，斜体和上下标要预留余量。宽度沿半径，高度沿切向。单行能排下时半径保持不变。若给定外缘不够，检查超出量并调整布局，不能静默截断。Python 可按相同的区间避让方法用实际 renderer 的文字包围盒计算。

```r
place_radial_labels <- function(angle_deg, width_pt, height_pt, inner_pt,
                                outer_pt = Inf, gap_pt = 0.6) {
  n <- length(angle_deg)
  stopifnot(n > 0L, n <= 5000L, length(width_pt) == n, length(height_pt) == n,
            length(inner_pt) == 1L, length(outer_pt) == 1L, length(gap_pt) == 1L,
            all(is.finite(c(angle_deg, width_pt, height_pt, inner_pt, gap_pt))),
            inner_pt > 0, outer_pt > inner_pt, gap_pt >= 0,
            all(width_pt > 0), all(height_pt > 0))
  a <- angle_deg %% 360 * pi / 180
  half <- atan2((height_pt + gap_pt) / 2, inner_pt)
  # 邻居跨越 0 度时仍按较短的角差判断。
  idx <- order(a)
  starts <- which.max(diff(c(a[idx], a[idx[1L]] + 2 * pi)))
  idx <- idx[(starts + seq_len(n) - 1L) %% n + 1L]
  fit <- function(sequence) {
    r <- rep(NA_real_, n)
    for (i in sequence) {
      delta <- abs(a - a[i])
      near <- which(!is.na(r) & pmin(delta, 2 * pi - delta) < half + half[i])
      base <- inner_pt
      for (j in near[order(r[near])]) {
        if (base + width_pt[i] + gap_pt <= r[j]) break
        base <- max(base, r[j] + width_pt[j] + gap_pt)
      }
      r[i] <- base
    }
    r
  }
  plans <- lapply(list(idx, rev(idx), order(-width_pt, a)), fit)
  extent <- vapply(plans, function(r) max(r + width_pt), numeric(1))
  best <- which.min(extent)
  list(radius_pt = plans[[best]], required_outer_pt = extent[best],
       overflow_pt = max(0, extent[best] - outer_pt))
}
```

先用相同画布单绘文字与刻度，在工作区核对角度、上下两端外缘和画图区内部裁切。用 `compare_label_layouts` 比较同一套文字，确认没有删名或缩小字号，再将函数放进交付的 `plot.R`。不要依赖工作区文件。用 circlize 时按单元真实径长换算 y 值，清理环图状态后再关闭设备。耗时的默认图与各次参数回放分开运行。最终 PDF、PNG 和参考图仍须一起通过正式复核。
