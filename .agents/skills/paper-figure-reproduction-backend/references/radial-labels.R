# Radial text for an existing base-R plot centred on data coordinates (0,0).
# theta is the mathematical angle in degrees, as in circlize cell metadata.
# Pass circlize(x,y)[,1] unchanged. Only for bearings clockwise from north,
# convert once to theta = (90 - bearing) %% 360 before calling this function.
# The anchor radius is in plot coordinates. All clearances are in points.
radial_labels <- function(theta, labels, radius, pt, face = 1L, col = "black",
                          family = par("family"), upright = TRUE, paired = NULL,
                          space_pt = NULL, gap_pt = 1, inset_pt = 1.5,
                          group = NULL, mark = NULL, mark_pt = 6, mark_face = 1L,
                          mark_col = "black", mark_gap_pt = 2, mark_min_pt = 0,
                          mark_family = par("family"), draw = TRUE, projected = FALSE,
                          tracking_em = 0) {
  n <- length(theta)
  if (!n) return(invisible(NULL))
  expand <- function(x) {
    if (!length(x) %in% c(1L, n) || anyNA(x)) stop("Use one value or one per label.")
    rep_len(x, n)
  }
  labels <- as.list(labels)
  pt <- expand(pt)
  face <- expand(face)
  col <- expand(col)
  # Allow extra clearance for the quantised Type 1 outlines in base PDF.
  # An explicit spacing always overrides the device default.
  if (is.null(space_pt)) space_pt <- if (identical(names(grDevices::dev.cur()), "pdf")) .30 else .15
  stopifnot(length(labels) == n, all(is.finite(theta)), all(is.finite(pt)), all(pt > 0),
            length(radius) == 1L, is.finite(radius), radius > 0, !anyNA(labels),
            length(space_pt) == 1L, is.logical(projected), length(projected) == 1L, !is.na(projected),
            all(is.finite(c(space_pt, gap_pt, inset_pt, mark_gap_pt, mark_min_pt))),
            min(space_pt, gap_pt, inset_pt, mark_gap_pt, mark_min_pt) >= 0)
  # Force promises before changing the graphics state.
  force(family)
  force(mark_family)
  old <- par(family = family, xpd = NA, cex = 1)
  on.exit(par(old), add = TRUE)
  usr <- par("usr")
  size <- par("pin") * 72
  scale <- size / c(diff(usr[1:2]), diff(usr[3:4]))
  if (any(!is.finite(scale) | scale <= 0) || par("xlog") || par("ylog")) {
    stop("Use increasing linear coordinates for radial text.")
  }
  ellipse <- abs(scale[1] / scale[2] - 1) > 1e-5
  if (ellipse && (!projected || !is.null(paired) || !is.null(mark))) {
    stop("Use asp = 1, or projected = TRUE for a single row with separately drawn annotations.")
  }
  center <- -usr[c(1, 3)] * scale
  if (any(center <= 0 | center >= size)) stop("The plot must contain its origin.")
  # Bearings and distances below are physical page values. Never stretch
  # the glyphs or move a name to a second track to clear a neighbour.
  rate <- unname(scale[1])
  a <- (90 - theta) %% 360
  if (ellipse) {
    t <- theta * pi / 180
    axis <- complex(real = cos(t) * scale[1], imaginary = sin(t) * scale[2])
    rate <- Mod(axis)
    a <- (90 - Arg(axis) * 180 / pi) %% 360
  }
  base <- radius * rate
  # R's vector strwidth call can reuse the first cex or face. Measure
  # one string at a time, including actual styles and plotmath expressions.
  measure <- function(value, size, font) {
    if (is.language(value) && !is.expression(value)) value <- as.expression(list(value))
    label_metrics(value, size, font)
  }
  metric <- vapply(seq_len(n), function(i) measure(labels[[i]], pt[i], face[i]),
                   c(width = 0, height = 0))
  # Leave ticks and plotmath intact. Only actual sector identifiers request tracking.
  stopifnot(is.numeric(tracking_em), length(tracking_em) == 1L,
            is.finite(tracking_em), tracking_em >= 0)
  steps <- vapply(seq_len(n), function(i) {
    if (tracking_em == 0 || !is.character(labels[[i]]) ||
        !grepl("[a-zA-Z]", labels[[i]])) return(0)
    name_tracking(labels[[i]], pt[i], tracking_em)
  }, numeric(1))
  width <- metric["width", ]
  for (i in which(steps > 0)) width[i] <- width[i] + (nchar(labels[[i]]) - 1L) * steps[i]
  heights <- metric["height", ]
  half <- angle_pad(heights + space_pt, base)
  limit <- page_limit(a, center, size, heights / 2 + inset_pt)
  # NULL follows a single rim. Request paired or adaptive rows explicitly
  # only for a source drawing that uses them (including separate tick axes).
  shift <- numeric(n)
  if (is.null(paired)) {
    at <- rep_len(base, n)
    if (all(vapply(labels, is.character, logical(1))) && requireNamespace("pdftools", quietly = TRUE)) {
      shift <- fit_radial_names(unlist(labels), a, at, width, pt, face, upright, space_pt, steps)
    }
  } else {
    at <- pack_item_rays(a, half, width, base, limit, gap_pt, paired)
  }
  ends <- at + width
  paint <- function(value, angle, start, size, font, color, tangent = 0, step = 0) {
    if (!draw) return(invisible(NULL))
    if (is.language(value) && !is.expression(value)) value <- as.expression(list(value))
    direction <- exp(1i * (90 - angle) * pi / 180)
    flip <- upright && Re(direction) < 0
    z <- (start + 1i * tangent) * direction
    paint_name(Re(z) / scale[1], Im(z) / scale[2], value, (90 - angle + 180 * flip) %% 360,
               flip, size, font, color, step, scale)
  }
  for (i in order(at, a)) paint(labels[[i]], a[i], at[i], pt[i], face[i], col[i], shift[i], steps[i])
  symbols <- data.frame(group = character(), angle = numeric(), start = numeric(),
                        end = numeric(), half = numeric(), available = numeric())
  if (!is.null(mark)) {
    if (length(group) != n || anyNA(group) || any(!nzchar(group)) ||
        length(mark) != n || anyNA(mark) || !is.character(mark)) {
      stop("Supply a group and a verified mark for each label. Use empty marks for untested groups.")
    }
    par(family = mark_family)
    group <- as.character(group)
    # Resolve style vectors by label or by an explicit group key. Never
    # silently reuse the first colour, font or size for the other groups.
    mark_values <- function(v) {
      if (length(v) == 1L && is.null(names(v))) return(rep(v, n))
      if (!is.null(names(v)) && !anyDuplicated(names(v)) &&
          setequal(names(v), unique(group))) return(unname(v[group]))
      if (length(v) == n) return(unname(v))
      stop("Supply one annotation style, one per name or a named value per group.")
    }
    sizes <- mark_values(mark_pt)
    fonts <- mark_values(mark_face)
    colors <- mark_values(mark_col)
    if (!is.numeric(sizes) || any(!is.finite(sizes) | sizes <= 0) ||
        !is.numeric(fonts) || any(!fonts %in% 1:5) || anyNA(colors)) {
      stop("Check the sizes, faces and colours of group annotations.")
    }
    # A group may cross the seam but cannot occupy disconnected arcs.
    ring <- rle(group[order(a)])$values
    if (is.null(paired)) mark_min_pt <- max(mark_min_pt, width)
    if (length(ring) > 1L && ring[1] == tail(ring, 1)) ring <- ring[-1]
    if (anyDuplicated(ring)) stop("Supply contiguous groups or draw their annotations separately.")
    for (id in ring) {
      rows <- which(group == id)
      value <- unique(mark[rows])
      if (length(value) != 1L) stop("Inconsistent marks within a group.")
      if (!nzchar(value)) next
      rays <- sort(a[rows])
      seam <- which.max(diff(c(rays, rays[1L] + 360)))
      begin <- rays[seam %% length(rays) + 1L]
      mid <- begin + max((rays - begin) %% 360) / 2
      candidates <- unique(c(mid %% 360, rays))
      size_g <- unique(sizes[rows])
      font_g <- unique(fonts[rows])
      color_g <- unique(colors[rows])
      if (length(size_g) != 1L || length(font_g) != 1L || length(color_g) != 1L) {
        stop("Inconsistent annotation styles within a group.")
      }
      m <- measure(value, size_g, font_g)
      margin <- unname(angle_pad(m["height"] + space_pt, base))
      offsets <- vapply(candidates, function(b) {
        d <- abs(b - c(a, symbols$angle))
        close <- pmin(d, 360 - d) < margin + c(half, symbols$half)
        max(base + mark_min_pt, c(ends, symbols$end)[close]) + mark_gap_pt
      }, numeric(1))
      room <- page_limit(candidates, center, size, m["height"] / 2 + inset_pt)
      excess <- pmax(0, offsets + m["width"] - room)
      distance <- abs((candidates - mid + 180) %% 360 - 180)
      j <- order(excess, distance, offsets)[1L]
      paint(value, candidates[j], offsets[j], size_g, font_g, color_g)
      symbols[nrow(symbols) + 1L, ] <- list(id, candidates[j], offsets[j],
                                           offsets[j] + m["width"], margin, room[j])
    }
  }
  excess <- c(ends - limit, symbols$end - symbols$available)
  if (any(excess > 0)) {
    warning(sprintf("%d radial labels need more room. Maximum shortfall %.2f pt.",
                    sum(excess > 0), max(excess)))
  }
  invisible(list(theta = theta, page_theta = (90 - a) %% 360,
                 radius = at / rate, end = ends / rate, tangent_pt = shift,
                 outer = max(ends / rate, symbols$end / scale[1]), pt_per_unit = rate,
                 mark_theta = setNames((90 - symbols$angle) %% 360, symbols$group),
                 overflow_pt = pmax(0, excess)))
}

# A single row on an existing circlize track. Resolve each centre from
# its own x limits, including unequal sector widths and reversed axes.
circos_label_row <- function(sectors, labels, track.index, y, pt, face = 1L,
                             col = "black", family = par("family"), upright = TRUE,
                             space_pt = NULL, inset_pt = 1.5, draw = TRUE,
                             tracking_em = NULL) {
  if (!requireNamespace("circlize", quietly = TRUE)) stop("This track requires circlize.")
  sectors <- as.character(sectors)
  if (!length(sectors) || length(labels) != length(sectors) || anyNA(sectors) ||
      any(!nzchar(sectors)) || anyDuplicated(sectors) ||
      !all(sectors %in% circlize::get.all.sector.index()) ||
      length(track.index) != 1L || !is.numeric(track.index) ||
      !track.index %in% circlize::get.all.track.index() ||
      length(y) != 1L || !is.numeric(y) || !is.finite(y)) {
    stop("Supply one label per distinct existing sector, one track and one radial position.")
  }
  polar <- vapply(sectors, function(id) {
    x <- circlize::get.cell.meta.data("xlim", sector.index = id, track.index = track.index)
    circlize::circlize(mean(x), y, sector.index = id, track.index = track.index)[1, ]
  }, numeric(2), USE.NAMES = FALSE)
  if (any(!is.finite(polar)) || diff(range(polar[2, ])) > 1e-7) {
    stop("Choose a common radius. Check the y limits of the selected track.")
  }
  if (is.null(tracking_em)) {
    tracking_em <- if (identical(names(grDevices::dev.cur()), "cairo_pdf")) .03 else 0
  }
  fit <- radial_labels(polar[1, ], labels, polar[2, 1], pt, face = face, col = col,
                       family = family, upright = upright, space_pt = space_pt,
                       inset_pt = inset_pt, draw = draw, projected = TRUE, tracking_em = tracking_em)
  fit$sectors <- sectors
  invisible(fit)
}
