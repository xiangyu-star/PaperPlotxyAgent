# Radial text for an existing base-R plot with equal x/y scale and origin (0,0).
# theta is the mathematical angle in degrees, as in circlize cell metadata.
# Pass circlize(x,y)[,1] unchanged. Only for bearings clockwise from north,
# convert once to theta = (90 - bearing) %% 360 before calling this function.
# The anchor radius is in plot coordinates. All clearances are in points.
radial_labels <- function(theta, labels, radius, pt, face = 1L, col = "black",
                          family = par("family"), upright = TRUE, paired = NULL,
                          space_pt = .15, gap_pt = 1, inset_pt = 1.5,
                          group = NULL, mark = NULL, mark_pt = 6, mark_face = 1L,
                          mark_col = "black", mark_gap_pt = 2, mark_min_pt = 0,
                          mark_family = par("family"), draw = TRUE) {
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
  stopifnot(length(labels) == n, all(is.finite(theta)), all(is.finite(pt)), all(pt > 0),
            length(radius) == 1L, is.finite(radius), radius > 0, !anyNA(labels),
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
  if (any(scale <= 0) || abs(scale[1] / scale[2] - 1) > 1e-5) {
    stop("Use equal x and y scales (asp = 1) before placing radial text.")
  }
  center <- -usr[c(1, 3)] * scale
  if (any(center <= 0 | center >= size)) stop("The plot must contain its origin.")
  base <- radius * scale[1]
  a <- (90 - theta) %% 360
  # R's vector strwidth call can reuse the first cex or face. Measure
  # one string at a time, including actual styles and plotmath expressions.
  measure <- function(value, size, font) {
    if (is.language(value) && !is.expression(value)) value <- as.expression(list(value))
    label_metrics(value, size, font)
  }
  metric <- vapply(seq_len(n), function(i) measure(labels[[i]], pt[i], face[i]),
                   c(width = 0, height = 0))
  width <- metric["width", ]
  heights <- metric["height", ]
  half <- angle_pad(heights + space_pt, base)
  limit <- page_limit(a, center, size, heights / 2 + inset_pt)
  # NULL follows a single rim. Request paired or adaptive rows explicitly
  # only for a source drawing that uses them (including separate tick axes).
  shift <- numeric(n)
  if (is.null(paired)) {
    at <- rep(base, n)
    if (all(vapply(labels, is.character, logical(1))) && requireNamespace("pdftools", quietly = TRUE)) {
      shift <- fit_radial_names(unlist(labels), a, at, width, pt, face, upright, space_pt)
    }
  } else {
    at <- pack_item_rays(a, half, width, base, limit, gap_pt, paired)
  }
  ends <- at + width
  paint <- function(value, angle, start, size, font, color, tangent = 0) {
    if (!draw) return(invisible(NULL))
    if (is.language(value) && !is.expression(value)) value <- as.expression(list(value))
    z <- (start / scale[1]) * exp(1i * (90 - angle) * pi / 180)
    flip <- upright && Re(z) < 0
    z <- z + (1i * tangent / scale[1]) * exp(1i * (90 - angle) * pi / 180)
    text(Re(z), Im(z), value, srt = (90 - angle + 180 * flip) %% 360,
         adj = c(as.integer(flip), .5), cex = size / par("ps"), font = font, col = color)
  }
  for (i in order(at, a)) paint(labels[[i]], a[i], at[i], pt[i], face[i], col[i], shift[i])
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
  invisible(list(theta = theta, radius = at / scale[1], end = ends / scale[1], tangent_pt = shift,
                 outer = max(ends, symbols$end) / scale[1], pt_per_unit = unname(scale[1]),
                 mark_theta = setNames((90 - symbols$angle) %% 360, symbols$group),
                 overflow_pt = pmax(0, excess)))
}
