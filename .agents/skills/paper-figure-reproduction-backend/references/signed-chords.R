# Signed membership matrix. Rows are displayed items, columns are comparisons.
# A zero means no displayed link. Validate missing values upstream.
signed_chord_layout <- function(x, source_degrees = c(24, 24), group_gap = 1,
                                source_gap = 0.2, bearing = 0, source_totals = NULL,
                                item_weight = 0, source_offsets = NULL, bearing_anchor = "center",
                                edge_rank = NULL) {
  stopifnot(is.matrix(x), is.numeric(x), all(x %in% -1:1), ncol(x) >= 2,
            nrow(x) > 0, !is.null(rownames(x)), !is.null(colnames(x)),
            !anyNA(dimnames(x)[[1]]), !anyNA(dimnames(x)[[2]]),
            all(nzchar(rownames(x))), all(nzchar(colnames(x))),
            !anyDuplicated(rownames(x)), !anyDuplicated(colnames(x)),
            all(rowSums(abs(x)) > 0), length(source_degrees) == 2L,
            all(is.finite(source_degrees)), all(source_degrees > 0),
            length(group_gap) == 1, group_gap >= 0, length(source_gap) == 1,
            is.finite(group_gap), is.finite(source_gap), source_gap >= 0,
            length(bearing) == 1, is.finite(bearing), is.numeric(item_weight),
            length(item_weight) == 1, is.finite(item_weight), item_weight >= 0)
  k <- ncol(x)
  counts <- c(colSums(x == 1), colSums(x == -1))
  if (is.null(source_totals)) source_totals <- counts
  if (is.null(source_offsets)) source_offsets <- numeric(2L * k)
  stopifnot(is.numeric(source_totals), length(source_totals) == 2 * k,
            all(is.finite(source_totals)), all(source_totals >= counts),
            is.numeric(source_offsets), length(source_offsets) == 2 * k,
            all(is.finite(source_offsets)), all(source_offsets >= 0),
            all(source_offsets <= source_totals - counts),
            length(bearing_anchor) == 1L, bearing_anchor %in% c("center", "start"))
  if (!is.null(edge_rank)) {
    # Priorities must be unambiguous at both ends of every visible link.
    stopifnot(is.matrix(edge_rank), is.numeric(edge_rank), identical(dimnames(edge_rank), dimnames(x)),
              all(is.finite(edge_rank)), all(edge_rank == floor(edge_rank)), all(edge_rank >= 0),
              all(edge_rank <= 2^53 - 1), all((edge_rank > 0) == (x != 0)),
              !anyDuplicated(edge_rank[x != 0]))
  }
  # Membership takes precedence over an empty slot, including in the
  # negative bank. A missing source sorts after either observed direction.
  signature <- apply(x, 1L, function(z) paste0(match(z, c(1L, -1L, 0L)), collapse = ""))
  score <- rowSums(x)
  # In fixed-bank mode, opposite openings have prescribed angular widths.
  # With a positive item weight all sources and items use one angular
  # scale. Count every internal separator once, including those between
  # adjacent items of the same pattern. The second opening can drift.
  item_gap <- 0
  if (item_weight > 0) {
    active <- source_totals > 0
    patterns <- length(unique(signature))
    breaks <- patterns + 2L
    gaps <- group_gap * breaks + source_gap * (sum(active) + nrow(x) - breaks)
    if (gaps >= 360) stop("Separators occupy the full circumference.")
    unit <- (360 - gaps) / (sum(source_totals) + nrow(x) * item_weight)
    source_degrees <- vapply(list(seq_len(k), k + seq_len(k)), function(ids) {
      sum(source_totals[ids]) * unit + (sum(active[ids]) - 1L) * source_gap
    }, numeric(1))
    item_gap <- source_gap
  }
  groups <- list()
  sec <- data.frame()
  for (side in 1:2) {
    ids <- if (side == 1) seq_len(k) else 2 * k + 1L - seq_len(k)
    ids <- ids[source_totals[ids] > 0]
    rows <- which(if (side == 1) score > 0 else score <= 0)
    if (!length(ids) || !length(rows)) stop("Opposite source arcs require both signs and two item banks.")
    rows <- rows[order(sign(score[rows]), -abs(score[rows]), signature[rows], method = "radix")]
    sets <- split(rows, factor(signature[rows], levels = unique(signature[rows])))
    arc <- source_degrees[side] - (length(ids) - 1L) * source_gap
    item_width <- if (item_weight > 0) item_weight * unit else {
      (180 - sum(source_degrees) / 2 - (length(sets) + 1L) * group_gap) / length(rows)
    }
    if (min(arc, item_width) <= 0) stop("Too little arc remaining for these gaps.")
    widths <- source_totals[ids] / sum(source_totals[ids]) * arc
    sec <- rbind(sec, data.frame(key = paste0("s", ids), source = ids, extent = source_totals[ids],
                                 width = widths, gap = c(rep(source_gap, length(ids) - 1L), group_gap)),
                 data.frame(key = paste0("g", seq_along(sets) + length(groups)), source = 0L,
                            extent = lengths(sets),
                            width = item_width * lengths(sets) + item_gap * (lengths(sets) - 1L),
                            gap = group_gap))
    groups <- c(groups, unname(sets))
  }
  rownames(sec) <- NULL
  first <- if (bearing_anchor == "start") bearing else bearing - source_degrees[1] / 2
  sec$start <- 90 - first - c(0, head(cumsum(sec$width + sec$gap), -1))
  stopifnot(abs(sum(sec$width + sec$gap) - 360) < 1e-7)
  # Every destination spans one cell. Its edges share that cell equally.
  g <- which(sec$source == 0)
  item <- unlist(groups, use.names = FALSE)
  dst <- rep(g, lengths(groups))
  slot <- sequence(lengths(groups)) - 1L
  pitch <- (sec$width[dst] + item_gap) / sec$extent[dst]
  cell_width <- pitch - item_gap
  angle <- sec$start[dst] - slot * pitch - cell_width / 2
  idx <- which(t(x[item, , drop = FALSE]) != 0, arr.ind = TRUE)
  id <- idx[, 1] + ifelse(x[cbind(item[idx[, 2]], idx[, 1])] > 0, 0L, k)
  origin <- match(id, sec$source)
  # Use the observed order if supplied. Otherwise reverse the cyclic
  # source order within each item to avoid unnecessary local crossings.
  rank <- if (is.null(edge_rank)) {
    -((origin - dst[idx[, 2]]) %% nrow(sec))
  } else edge_rank[cbind(item[idx[, 2]], idx[, 1])]
  index <- order(idx[, 2], rank)
  rid <- idx[index, 2]
  origin <- origin[index]
  degrees <- rowSums(abs(x[item, , drop = FALSE]))
  from <- numeric(length(origin))
  for (i in unique(origin)) {
    ix <- which(origin == i)
    cyc <- (dst[rid[ix]] - i) %% nrow(sec)
    priority <- if (is.null(edge_rank)) order(-cyc, -rid[ix]) else order(rank[index[ix]])
    from[ix[priority]] <- source_offsets[sec$source[i]] + seq_along(ix) - 1
  }
  edge <- data.frame(source = sec$source[origin], item = item[rid], origin = origin, target = dst[rid],
                     from = from, to = slot[rid] + (sequence(degrees) - 1) / degrees[rid],
                     to_width = 1 / degrees[rid])
  # Keep the normalized slot coordinates for tabular output. The angular
  # endpoints exclude separators in both the standalone and compact renderer.
  edge$source_width_deg <- sec$width[origin] / sec$extent[origin]
  if (!is.null(edge_rank)) edge$placement_rank <- rank[index]
  edge$source_start_deg <- 90 - sec$start[origin] + edge$from * edge$source_width_deg
  edge$target_width_deg <- edge$to_width * cell_width[rid]
  edge$target_start_deg <- 90 - angle[rid] + (edge$to - slot[rid] - .5) * cell_width[rid]
  list(x = x, sectors = sec, groups = groups, edge = edge, counts = counts,
       source_degrees = source_degrees,
       items = data.frame(item = item, sector = dst, slot = slot,
                          angle = angle, width = cell_width))
}

# Run with links = FALSE first for a fast, full-size layout proof.
draw_signed_chords <- function(layout, palette, titles, highlights = character(), links = TRUE,
                               transparency = .08, origin_fraction = 1, radius = .34,
                               track_width = .019, track_gap = .005, grid_width = .032,
                               grid_gap = .022, label_gap = .013, label_pt = 6, title_pt = 11,
                               axis_pt = 6, axis_ticks = TRUE, text_col = "grey42",
                               grid_col = "grey73", emphasis = c("#CC2027", "#295998"),
                               family = "Helvetica", cell_gap = .05, label_rows = 1L,
                               row_gap_pt = 1, title_offset = 0) {
  stopifnot(requireNamespace("circlize", quietly = TRUE))
  x <- layout$x
  s <- layout$sectors
  k <- ncol(x)
  stopifnot(length(palette) == 2 * k, length(titles) == 2 * k, length(emphasis) == 2L,
            transparency >= 0, transparency <= 1, origin_fraction > 0, origin_fraction <= 1,
            radius > 0, radius < .5, cell_gap >= 0, cell_gap < 1,
            min(track_width, grid_width, label_pt, title_pt, axis_pt) > 0,
            min(track_gap, grid_gap, label_gap, row_gap_pt) >= 0, label_rows %in% 1:3)
  old <- graphics::par(mar = rep(0, 4), xpd = NA, xaxs = "i", yaxs = "i", family = family)
  circlize::circos.clear()
  on.exit({circlize::circos.clear(); graphics::par(old)}, add = TRUE)
  lim <- c(-.5, .5) / radius
  circlize::circos.par(start.degree = s$start[1], gap.after = s$gap, clock.wise = TRUE,
                       cell.padding = rep(0, 4), canvas.xlim = lim, canvas.ylim = lim)
  circlize::circos.initialize(factor(s$key, levels = s$key), xlim = cbind(0, s$extent),
                             sector.width = s$width)
  edge <- layout$edge
  if (links) {
    colours <- grDevices::adjustcolor(palette, alpha.f = 1 - transparency)
    for (i in seq_len(nrow(edge))) {
      a <- edge$origin[i]
      b <- edge$target[i]
      src <- (edge$from[i] + 0:1) * origin_fraction
      dst <- (edge$target_start_deg[i] - (90 - s$start[b]) + c(0, edge$target_width_deg[i])) *
             s$extent[b] / s$width[b]
      dst <- pmax(0, pmin(s$extent[b], dst))
      circlize::circos.link(s$key[a], src, s$key[b], dst, rou = 1,
                            col = colours[edge$source[i]], border = NA)
    }
  }
  # Annuli and type share the same coordinates as the link endpoints.
  band <- function(start, end, low, high, fill) {
    theta <- seq(start, end, length.out = max(2L, ceiling(abs(start - end) * 4) + 1L)) * pi / 180
    z <- c(low * exp(1i * theta), high * exp(1i * rev(theta)))
    graphics::polygon(Re(z), Im(z), col = fill, border = NA)
  }
  label <- function(a, r, txt, size, colour, face = 1L, flip = FALSE) {
    z <- r * exp(1i * a * pi / 180)
    reverse <- flip && Re(z) < 0
    graphics::text(Re(z), Im(z), txt, adj = c(as.integer(reverse), .5),
                   srt = (a + 180 * reverse) %% 360, cex = size / graphics::par("ps"),
                   col = colour, font = face)
  }
  lo <- 1 + grid_gap
  hi <- lo + grid_width
  outer <- hi + k * (track_width + track_gap)
  unit_pt <- min(graphics::par("pin")) * 72 * radius
  label_r <- rep(outer + label_gap, nrow(x))
  if (label_rows > 1L) {
    # Break a crowded label run into lanes without dropping names or rotating the plot.
    # Keep the original anchor angles. Leave short isolated runs on the first lane.
    widths <- graphics::strwidth(rownames(x), font = 4L, cex = label_pt / graphics::par("ps"),
                                 units = "inches") * 72
    for (ids in layout$groups) {
      if (length(ids) < 2L) next
      lanes <- (seq_along(ids) - 1L) %% label_rows
      for (i in order(lanes)) {
        if (lanes[i] == 0L) next
        near <- intersect(seq_along(ids), seq.int(i - label_rows + 1L, i + label_rows - 1L))
        prev <- ids[near[lanes[near] < lanes[i]]]
        label_r[ids[i]] <- max(label_r[prev] + (widths[prev] + row_gap_pt) / unit_pt)
      }
    }
  }
  for (i in which(s$source > 0)) {
    a <- s$start[i]
    id <- s$source[i]
    band(a, a - s$width[i], lo, hi, palette[id])
    if (axis_ticks && origin_fraction == 1) {
      # An axis with a compressed origin is schematic. Never show a fictitious scale.
      v <- s$extent[i]
      at <- pretty(c(0, v), n = max(1L, floor(s$width[i] / 2.5)))
      at <- at[at >= 0 & at <= v & at == floor(at)]
      t <- a - s$width[i] * at / v
      z <- exp(1i * t * pi / 180)
      graphics::segments(Re(z) * hi, Im(z) * hi, Re(z) * (hi + .009), Im(z) * (hi + .009), lwd = .7)
      # Keep the tick itself when its number would collide with the next origin.
      gap_pt <- (s$width[i] + s$gap[i] - a + t) * pi / 180 * hi * radius *
        min(graphics::par("pin")) * 72
      for (j in which(gap_pt > axis_pt)) label(t[j], hi + .013, at[j], axis_pt, "black")
    }
    if (axis_ticks && origin_fraction != 1)
      label(a - s$width[i] / 2, hi + .017, paste0("n=", layout$counts[id]), axis_pt, "black")
    label(a - s$width[i] / 2, outer + label_gap + title_offset, titles[[id]], title_pt, "black", 2L)
  }
  for (g in seq_along(layout$groups)) {
    i <- which(s$source == 0)[g]
    rows <- layout$groups[[g]]
    a <- s$start[i]
    direction <- x[rows[1], ]
    for (lane in which(direction != 0)) {
      upper <- outer - (lane - 1L) * (track_width + track_gap)
      id <- lane + k * as.integer(direction[lane] < 0)
      band(a, a - s$width[i], upper - track_width, upper, palette[id])
    }
    positions <- layout$items[layout$items$sector == i, ]
    for (j in seq_along(rows)) {
      interval <- positions$width[j]
      start <- positions$angle[j] + interval / 2
      band(start - cell_gap * interval / 2, start - (1 - cell_gap / 2) * interval, lo, hi, grid_col)
      name <- rownames(x)[rows[j]]
      bold <- name %in% highlights && length(unique(direction[direction != 0])) == 1L
      colour <- if (bold) emphasis[if (any(direction > 0)) 1L else 2L] else text_col
      label(start - interval / 2, label_r[rows[j]], name, label_pt, colour, if (bold) 4L else 3L, TRUE)
    }
  }
  invisible(layout)
}
