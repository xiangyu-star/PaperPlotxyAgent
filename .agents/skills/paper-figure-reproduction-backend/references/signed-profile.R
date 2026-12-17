# A two-sided membership chord plot in physical points.
# The input matrix specifies the membership of each item. Counts and marks
# are never inferred from the width of a sector or a reference image.
read_membership <- function(root, keys) {
  read_tab <- function(name) {
    path <- file.path(root, "example_input", name)
    z <- read.delim(path, check.names = FALSE, colClasses = "character", quote = "",
                    na.strings = character(), comment.char = "", fileEncoding = "UTF-8")
    if (!nrow(z) || anyDuplicated(names(z))) stop("Empty input or duplicate fields in ", name)
    z
  }
  z <- read_tab("members.tsv")
  if (!all(c("item", keys) %in% names(z)) || any(!nzchar(trimws(z$item))) ||
      anyDuplicated(z$item) || anyNA(z$item)) stop("Expected one unique item per row and all source columns")
  flags <- as.matrix(z[, keys, drop = FALSE])
  if (!all(flags %in% c("-1", "0", "1"))) stop("Memberships must be explicitly coded -1, 0 or 1")
  storage.mode(flags) <- "integer"
  rownames(flags) <- z$item
  if (any(rowSums(abs(flags)) == 0L)) stop("Every displayed item needs at least one link")
  ranks <- NULL
  order_keys <- paste0("rank.", keys)
  supplied <- names(z)[startsWith(names(z), "rank.")]
  if (length(supplied)) {
    if (!setequal(supplied, order_keys)) stop("Provide rank.<key> for every source or omit all rank fields")
    ranks <- as.matrix(z[, order_keys, drop = FALSE])
    if (any(!grepl("^[0-9]+$", ranks))) stop("Use integer priorities, with zero for absent links")
    storage.mode(ranks) <- "double"
    dimnames(ranks) <- dimnames(flags)
  }
  if (!"emphasis" %in% names(z)) z$emphasis <- "0"
  if (!all(z$emphasis %in% c("0", "1"))) stop("emphasis must be 0 or 1")
  if (!"mark" %in% names(z)) z$mark <- ""
  if (anyNA(z$mark)) stop("Use an empty field for an unavailable annotation")
  if (nrow(z) > 5000 || any(nchar(z$item) > 256L | nchar(z$mark) > 80L)) {
    stop("This layout supports up to 5000 items, 256 characters per label and 80 per annotation")
  }
  signature <- apply(flags, 1, paste, collapse = ",")
  distinct <- vapply(split(z$mark, signature), function(v) length(unique(v)), integer(1))
  if (any(distinct > 1L)) stop("One direction pattern has inconsistent annotations")
  counts <- c(colSums(flags == 1L), colSums(flags == -1L))
  totals <- counts
  offsets <- numeric(length(counts))
  file <- file.path(root, "example_input", "totals.tsv")
  if (file.exists(file)) {
    u <- read_tab("totals.tsv")
    if (!all(c("source", "positive", "negative") %in% names(u)) ||
        !setequal(u$source, keys) || anyDuplicated(u$source)) stop("Expected one total per source")
    u <- u[match(keys, u$source), ]
    totals <- as.numeric(c(u$positive, u$negative))
    if (!all(is.finite(totals) & totals >= counts & totals == floor(totals))) {
      stop("Each source total must be an integer at least as large as its visible membership")
    }
    # An optional leading blank belongs to the source axis. It is separate
    # from the gaps between sectors and does not add observations.
    read_offset <- function(key) {
      if (key %in% names(u)) as.numeric(u[[key]]) else numeric(nrow(u))
    }
    offsets <- c(read_offset("positive_offset"), read_offset("negative_offset"))
    if (!all(is.finite(offsets) & offsets >= 0 & offsets <= totals - counts)) {
      stop("Each source offset must lie between zero and the unlinked count")
    }
  }
  list(x = flags, emphasis = z$emphasis == "1", mark = z$mark, signature = signature,
       totals = totals, offsets = offsets, edge_rank = ranks)
}

# For sorted anchors, find the closest feasible centers. Forward bounds
# guarantee room for all earlier boxes. The backward pass reserves space
# for later labels. Never draw a label at a known-conflicting fallback.
pack_arc <- function(anchor, half, lower, upper) {
  n <- length(anchor)
  if (n == 0L) return(numeric())
  lo <- rep_len(lower, n)
  hi <- rep_len(upper, n)
  if (n > 1L) {
    distance <- half[-n] + half[-1L]
    for (i in 2:n) lo[i] <- max(lo[i], lo[i - 1L] + distance[i - 1L])
    for (i in (n - 1L):1L) hi[i] <- min(hi[i], hi[i + 1L] - distance[i])
  }
  if (any(lo > hi + 1e-7)) return(NULL)
  at <- pmin(hi, pmax(lo, anchor))
  if (n > 1L) {
    for (i in 2:n) at[i] <- max(at[i], at[i - 1L] + distance[i - 1L])
  }
  at
}

angle_pad <- function(height, r) atan2(height / 2, r) * 180 / pi

# Ray to the nearest edge of the device, allowing for off-centre drawings.
page_limit <- function(angle, center, size, inset) {
  x <- sin(angle * pi / 180)
  y <- cos(angle * pi / 180)
  distance <- function(v, i) {
    free <- ifelse(v >= 0, size[i] - center[i], center[i]) - inset
    free / pmax(abs(v), 1e-10)
  }
  pmin(distance(x, 1L), distance(y, 2L))
}

# Keep the bearing of every item. Only move type radially when the
# angular envelopes intersect. Try both reading directions and pack
# each connected section separately so one long label stays local.
pack_item_rays <- function(a, half, width, base, limit, gap, paired = FALSE) {
  n <- length(a)
  base <- rep_len(base, n)
  result <- base
  if (n < 2L) return(result)
  a <- a %% 360
  idx <- order(a)
  space <- diff(c(a[idx], a[idx[1L]] + 360))
  first <- which.max(space)
  idx <- idx[(first + seq_len(n) - 1L) %% n + 1L]
  axis <- cumsum(c(0, diff(a[idx]) %% 360))
  left <- axis - half[idx]
  right <- axis + half[idx]
  groups <- if (max(right) - min(left) >= 360) list(idx) else {
    split(idx, cumsum(c(TRUE, cummax(right)[-n] <= rev(cummin(rev(left)))[-1L])))
  }
  for (ix in groups[lengths(groups) > 1L]) {
    neighbours <- lapply(seq_along(ix), function(i) {
      delta <- abs(a[ix] - a[ix[i]])
      which(pmin(delta, 360 - delta) < half[ix] + half[ix[i]])
    })
    fit <- function(sequence) {
      r <- rep(NA_real_, length(ix))
      for (i in sequence) {
        near <- neighbours[[i]]
        near <- near[!is.na(r[near])]
        next_r <- base[ix[i]]
        for (j in near[order(r[near])]) {
          if (next_r + width[ix[i]] + gap <= r[j]) break
          next_r <- max(next_r, r[j] + width[ix[j]] + gap)
        }
        r[i] <- next_r
      }
      r
    }
    along <- seq_along(ix)
    # A run of adjacent conflicts admits two alternating rows. Check the
    # actual circular graph, including the seam, before choosing a parity.
    if (paired && all(vapply(along, function(i) {
      all(abs(neighbours[[i]] - i) <= 1L)
    }, logical(1)))) {
      paired_plan <- function(outer) {
        r <- base[ix]
        ends <- r + width[ix]
        lo <- pmax(0, pmax(c(0, head(ends, -1)), c(tail(ends, -1), 0)) + gap - r)
        hi <- limit[ix] - width[ix] - r
        # Keep a common baseline where possible, lifting only long neighbours.
        target <- unname(quantile(lo[outer], .7))
        r[outer] <- r[outer] + pmax(lo[outer], pmin(hi[outer], target))
        r
      }
      odd <- along %% 2L == 1L
      options <- list(paired_plan(odd), paired_plan(!odd))
      score <- vapply(options, function(r) {
        end <- r + width[ix]
        c(max(0, end - limit[ix]), max(end), sum(r))
      }, numeric(3))
      best <- order(score[1L, ], score[2L, ], score[3L, ])[1L]
      if (score[1L, best] == 0) {
        result[ix] <- options[[best]]
        next
      }
    }
    # When every second label can stay near the rim, a sequential first-fit
    # pass may still create a third row. Try both alternations, using the
    # actual local widths and the full conflict graph, including the seam.
    odd <- along %% 2L == 1L
    plans <- lapply(list(along, rev(along), order(limit[ix] - width[ix]),
                         order(-width[ix]), order(width[ix]), order(-half[ix]),
                         c(along[odd], along[!odd]), c(along[!odd], along[odd])), fit)
    score <- vapply(plans, function(r) {
      end <- r + width[ix]
      travel <- r - base[ix]
      c(max(0, end - limit[ix]), max(travel), sum(travel), max(end))
    }, numeric(4))
    best <- order(score[1L, ], score[2L, ], score[3L, ], score[4L, ])[1L]
    result[ix] <- plans[[best]]
  }
  result
}

# Measure on the active PDF device, including substituted and embedded fonts.
label_metrics <- function(value, pt, face) {
  scale <- pt / par("ps")
  width <- strwidth(value, units = "inches", cex = scale, font = face) * 72
  height <- strheight(value, units = "inches", cex = scale, font = face) * 72
  c(width = unname(width), height = max(height, pt * .91))
}

# Superscripts are data, never R code. A title such as "Class {Y}^+" has
# an upright prefix, an italic term in braces and a superscript after ^.
heading_terms <- function(text) {
  parts <- regmatches(text, regexec("^([^{}]*)\\{([^{}]+)\\}(?:\\^([^{}]*))?$", text, perl = TRUE))[[1]]
  if (length(parts)) parts[2:4] else text
}

# The adapter for user-supplied base plots accepts plotmath expressions.
parse_heading <- function(text, face) {
  parts <- heading_terms(text)
  if (length(parts) == 1L) return(text)
  a <- parts[1]
  b <- parts[2]
  c <- parts[3]
  if (face %in% c(2L, 4L)) {
    if (!nzchar(c)) return(as.expression(bquote(bold(.(a)) * bolditalic(.(b)))))
    return(as.expression(bquote(bold(.(a)) * bolditalic(.(b))^bold(.(c)))))
  }
  if (!nzchar(c)) return(as.expression(bquote(plain(.(a)) * italic(.(b)))))
  as.expression(bquote(plain(.(a)) * italic(.(b))^plain(.(c))))
}

# Use the advance of the italic term on this device. Plotmath can add a
# second italic correction and lift small superscripts far above the caps.
# Keep the three runs editable and rotate them about a common baseline.
heading_runs <- function(text, pt, face) {
  terms <- heading_terms(text)
  sizes <- pt
  faces <- face
  lift <- 0
  if (length(terms) == 3L) {
    roman <- if (face %in% c(2L, 4L)) 2L else 1L
    faces <- c(roman, roman + 2L, roman)
    sizes <- pt * c(1, 1, .7)
    lift <- pt * c(0, 0, .38)
  }
  width <- vapply(seq_along(terms), function(i) {
    unname(label_metrics(terms[i], sizes[i], faces[i])["width"])
  }, numeric(1))
  start <- c(0, head(cumsum(width), -1L))
  # Leave a small side bearing for the slanted final stroke.
  if (length(terms) == 3L && nzchar(terms[3])) start[3] <- start[3] + .055 * pt
  keep <- nzchar(terms)
  list(text = terms[keep], start = start[keep], size = sizes[keep], face = faces[keep],
       lift = lift[keep], width = max(start + width),
       height = max(.91 * pt, .2 * pt + lift[keep] + .72 * sizes[keep]))
}

paint_heading <- function(runs, angle, radius, color, upright) {
  ray <- exp(1i * (90 - angle) * pi / 180)
  flip <- upright && Re(ray) < 0
  forward <- if (flip) -ray else ray
  origin <- ray * (radius + if (flip) runs$width else 0)
  rotation <- (90 - angle + 180 * flip) %% 360
  for (i in seq_along(runs$text)) {
    at <- origin + forward * complex(real = runs$start[i],
                                    imaginary = runs$lift[i] - .34 * runs$size[1L])
    text(Re(at), Im(at), runs$text[i], srt = rotation, adj = c(0, 0),
         cex = runs$size[i] / par("ps"), font = runs$face[i], col = color)
  }
}

# Reserve the projected height of a rotated heading, including a raised
# suffix. Keep a shared baseline wherever possible. A long tick elsewhere
# in the bank must not push an unrelated heading off the page.
heading_distances <- function(angle, width, height, center, size, preferred,
                              inner, pad, half, ticks, ends, tick_half) {
  x <- sin(angle * pi / 180)
  y <- cos(angle * pi / 180)
  edge <- function(v, across, axis) {
    space <- ifelse(v >= 0, size[axis] - center[axis], center[axis])
    (space - abs(across) * .65 * height - 1.25) / pmax(abs(v), 1e-10)
  }
  limit <- pmin(edge(x, y, 1L), edge(y, x, 2L)) - width
  position <- rep_len(preferred, length(angle))
  for (j in which(limit < position)) {
    delta <- abs(ticks - angle[j]) %% 360
    near <- pmin(delta, 360 - delta) <= half[j] + tick_half
    floor_r <- max(inner, ends[near]) + pad
    position[j] <- min(preferred, max(limit[j], floor_r))
  }
  position
}

# Add a small advance inside short Latin identifiers. Keep complex scripts,
# combining marks and phrases together so the device can shape them as usual.
name_tracking <- function(value, pt, em = .03) {
  if (!grepl("^[A-Za-z0-9][A-Za-z0-9_.+-]+$", value, perl = TRUE)) return(0)
  min(pt, 6) * em
}

# Convert advances from points back to plot units. Preserve device kerning
# by measuring suffixes, including the pair at each new glyph boundary.
# Flip around the inner end of the entire name, not each character.
paint_name <- function(x, y, value, rotation, flip, pt, face, col, step = 0,
                       pt_per_unit = c(1, 1)) {
  cex <- pt / par("ps")
  if (step == 0) {
    text(x, y, value, srt = rotation, adj = c(as.integer(flip), .5),
         cex = cex, font = face, col = col)
    return(invisible(NULL))
  }
  glyphs <- strsplit(value, "", fixed = TRUE)[[1]]
  index <- seq_along(glyphs) - 1L
  advance <- strwidth(substring(value, index + 1L), units = "inches",
                      cex = cex, font = face) * 72
  offset <- advance[1L] - advance + index * step
  if (flip) offset <- offset - advance[1L] - max(index) * step
  rad <- rotation * pi / 180
  text(x + offset * cos(rad) / pt_per_unit[1], y + offset * sin(rad) / pt_per_unit[2],
       glyphs, srt = rotation,
       adj = c(0, .5), cex = cex, font = face, col = col)
}

# Resolve only tangential conflicts inside each original slot. The name
# anchor stays on the same track; no identifier or link changes position.
fit_radial_names <- function(words, angle, radius, width, pt, face, upright, gap,
                             steps = numeric(length(words))) {
  n <- length(angle)
  shift <- numeric(n)
  native_pdf <- identical(names(grDevices::dev.cur()), "pdf")
  if (n < 2L || n > 1000L || (!native_pdf && !capabilities("cairo"))) return(shift)
  ix <- order(angle %% 360)
  jx <- c(ix[-1L], ix[1L])
  pitch <- (angle[jx] - angle[ix]) %% 360 * pi / 180
  d <- pitch * pmin(radius[ix], radius[jx])
  close <- d < 1.36 * pmax(pt[ix], pt[jx]) + gap
  if (!any(close)) return(shift)
  # Measure local ascenders and descenders on a matching device. Base PDF
  # rounds text sizes and has different glyph metrics from Cairo. Only the
  # working sheet is rasterized, never the artwork.
  path <- tempfile(fileext = ".pdf")
  on.exit(unlink(path), add = TRUE)
  scale <- 10L
  band <- 2 * ceiling(max(pt) * 1.1)
  span <- ceiling(min(max(width) + 6, max(pt) * 10 + 6))
  chunk <- min(n, max(1, floor(3200000 / (scale^2 * band * span))))
  # Fix raster positions by bearing so permuting input records cannot
  # change a glyph's sampling phase or the resulting clearance.
  batches <- split(ix, ceiling(seq_len(n) / chunk))
  left <- upright & sin(angle * pi / 180) < 0
  font <- par("family")
  if (!nzchar(font)) font <- "sans"
  if (native_pdf) {
    font <- switch(font, sans = "Helvetica", serif = "Times", mono = "Courier", font)
    grDevices::pdf(path, width = span / 72, height = band * chunk / 72,
                   family = font, pointsize = 10, onefile = TRUE, useDingbats = FALSE)
  } else {
    grDevices::cairo_pdf(path, width = span / 72, height = band * chunk / 72,
                         family = font, pointsize = 10, onefile = TRUE)
  }
  tryCatch({
    par(mar = rep(0, 4), xaxs = "i", yaxs = "i", xpd = NA, family = font)
    for (batch in batches) {
      plot.new()
      plot.window(c(-3, span - 3), c(0, band * chunk))
      for (k in seq_along(batch)) {
        i <- batch[k]
        paint_name(0, band * (chunk - k + .5), words[i], 180 * left[i],
                   left[i], pt[i], face[i], "black", steps[i])
      }
    }
  }, finally = grDevices::dev.off())
  top <- bottom <- vector("list", n)
  for (page in seq_along(batches)) {
    bitmap <- pdftools::pdf_render_page(path, page = page, dpi = 72 * scale)[1,,]
    batch <- batches[[page]]
    for (k in seq_along(batch)) {
      j <- batch[k]
      idx <- seq_len(band * scale)
      mask <- bitmap[, idx + (k - 1L) * band * scale] < as.raw(172)
      visible <- rowSums(mask) > 0
      extent <- function(z) {
        h <- (ncol(z) / 2 + 1 - max.col(z, ties.method = "first")) / scale
        h[!visible] <- -Inf
        pmax(h, c(-Inf, head(h, -1)), c(tail(h, -1), -Inf))
      }
      top[[j]] <- extent(mask)
      bottom[[j]] <- extent(mask[,rev(idx)])
    }
  }
  # Compare the two facing edges at matching distances from the centre.
  # A descender only needs space where the next label actually has ink.
  need <- rep(-Inf, n)
  for (k in which(close)) {
    i <- ix[k]
    j <- jx[k]
    pos <- seq_along(bottom[[i]])
    alt <- pos + round((radius[i] - radius[j]) * scale)
    ok <- alt >= 1 & alt <= length(top[[j]])
    if (!any(ok)) next
    space <- 2 * (radius[i] - 3 + pos[ok] / scale) * tan(pitch[k] / 2)
    lower <- bottom[[i]][pos[ok]]
    upper <- top[[j]][alt[ok]]
    # An italic descender can slip between two strokes in the next
    # name. Keep that optical adjustment within a tenth of an em so
    # tightly packed labels still read as separate lines of text.
    if (!any(is.finite(lower + upper))) next
    need[k] <- max(lower + upper + gap - space)
    # When the pitch is below cap height, avoid taking room away
    # from a neighbouring pair with a genuine stroke collision.
    em <- min(pt[i], pt[j])
    if (d[k] >= .7 * em) {
      envelope <- max(lower) + max(upper) - .1 * em
      need[k] <- max(need[k], envelope - d[k])
    }
  }
  # Adjacent pairs share any shortage. Displacements have opposite signs
  # in page coordinates and stay below one fifth of the local cell pitch.
  bound <- numeric(n)
  bound[ix] <- pmin(.2 * pmin(d, c(tail(d, 1), head(d, -1))), .18 * pt[ix])
  for (iter in 1:80) {
    excess <- pmax(0, need - shift[ix] + shift[jx])
    if (max(excess) < .001) break
    shift[ix] <- shift[ix] + .45 * (excess - c(tail(excess, 1), head(excess, -1)))
    shift <- pmin(bound, pmax(-bound, shift))
  }
  if (any(need - shift[ix] + shift[jx] > .05)) {
    warning("Single-row layout: inspect the remaining tight pairs on the exported PDF.")
  }
  shift
}

plot_signed_layout <- function(layout, data, p, palette, titles) {
  s <- layout$sectors
  k <- ncol(data$x)
  old <- par(mar = rep(0, 4), xaxs = "i", yaxs = "i", xpd = NA, family = p$font_family)
  on.exit(par(old), add = TRUE)
  plot.new()
  size <- par("pin") * 72
  center <- size / 2 + c(p$center_x_pt, p$center_y_pt)
  plot.window(c(-center[1], size[1] - center[1]), c(-center[2], size[2] - center[2]))
  radius <- min(size) * p$body_radius
  # All polar distances below are in physical points. Angles count clockwise
  # from twelve o'clock and remain unwrapped at the boundary between banks.
  start <- 90 - s$start
  end <- start + s$width
  point <- function(angle, r = 1) r * exp(1i * (90 - angle) * pi / 180)
  # Project the complete circular layout together. Set text on physical
  # page rays so a change of rim aspect never stretches individual glyphs.
  aspect <- p$body_aspect
  project <- function(angle, r = 1) {
    z <- point(angle, r)
    if (aspect == 1) z else complex(real = Re(z), imaginary = Im(z) / aspect)
  }
  bearing_on_page <- function(angle) {
    if (aspect == 1) return(angle)
    value <- 90 - Arg(project(angle)) * 180 / pi
    angle + ((value - angle + 180) %% 360 - 180)
  }
  ray_scale <- function(angle) if (aspect == 1) rep(1, length(angle)) else Mod(project(angle))
  ink <- function(col, opacity) grDevices::adjustcolor(col, alpha.f = opacity)
  border <- function(width, color) if (width > 0) color else NA
  band <- function(a, b, inner, outer, fill, stroke = NA, weight = 0) {
    t <- seq(a, b, length.out = max(2L, ceiling((b - a) * 3) + 1L))
    z <- c(project(t, inner), project(rev(t), outer))
    polygon(Re(z), Im(z), col = fill, border = stroke, lwd = max(.01, weight * 4 / 3))
  }
  rule <- function(a, b, width, col) {
    segments(Re(a), Im(a), Re(b), Im(b), col = col, lend = "butt", lwd = width * 4 / 3)
  }
  label <- function(a, r, value, pt, col, face, upright, tangent = 0, step = 0) {
    z <- point(a, r)
    flip <- upright && Re(z) < 0
    z <- z + 1i * tangent * point(a)
    rotation <- (90 - a + 180 * flip) %% 360
    paint_name(Re(z), Im(z), value, rotation, flip, pt, face, col, step)
  }
  # For each edge connect opposite boundaries of the source and target
  # intervals. Quadratic curves share controls so adjacent ribbons meet.
  edge <- layout$edge
  if (p$show_links) {
    t <- seq(0, 1, length.out = 81L)
    curve <- function(a, b) {
      mid <- (a + b) * (p$link_tension - .5)
      (1 - t)^2 * a + 2 * (1 - t) * t * mid + t^2 * b
    }
    a <- edge$source_start_deg + .5 * edge$source_width_deg
    b <- edge$target_start_deg + .5 * edge$target_width_deg
    da <- .5 * edge$source_width_deg * p$link_origin_fill
    db <- .5 * edge$target_width_deg * p$link_target_fill
    if (p$link_order %in% c("rank", "reverse_rank") && is.null(edge$placement_rank)) {
      stop("This painting order requires explicit rank.<key> columns in members.tsv")
    }
    paint <- switch(p$link_order, source = order(edge$source, edge$from),
                    rank = order(edge$placement_rank), reverse_rank = order(-edge$placement_rank),
                    target = seq_len(nrow(edge)), reverse = rev(seq_len(nrow(edge))),
                    narrow_last = order(-db))
    fills <- ink(palette, p$link_opacity)
    outline <- border(p$link_border_pt, p$link_border_color)
    for (i in paint) {
      z <- c(curve(project(a[i] - da[i]), project(b[i] + db[i])),
             curve(project(b[i] - db[i]), project(a[i] + da[i]))) * radius
      polygon(Re(z), Im(z), col = fills[edge$source[i]], border = outline,
              lwd = max(.01, p$link_border_pt * 4 / 3))
    }
  }
  base <- radius * (1 + p$grid_gap)
  grid_top <- base + p$grid_width * radius
  origin_base <- radius * (1 + p$origin_gap)
  origin_top <- origin_base + p$origin_width * radius
  outer <- grid_top + radius * (p$track_inset + k * p$track_width + (k - 1) * p$track_gap)
  items <- layout$items
  grid_angle <- 90 - items$angle[match(seq_len(nrow(data$x)), items$item)]
  item_angle <- bearing_on_page(grid_angle)
  label_r <- outer * ray_scale(grid_angle) + p$item_pad_pt
  item_high <- data$emphasis & p$emphasize
  item_size <- ifelse(item_high, p$accent_pt, p$item_pt)
  item_face <- ifelse(item_high, p$accent_face, p$item_face)
  item_col <- rep(p$item_color, length(item_angle))
  plus <- rowSums(data$x > 0) > 0
  minus <- rowSums(data$x < 0) > 0
  item_col[item_high & !minus] <- p$positive_accent
  item_col[item_high & !plus] <- p$negative_accent
  item_col[item_high & plus & minus] <- p$mixed_accent
  # Measure and draw in the same device font. Cairo may substitute a local
  # face. Restore the document family for marks, axes and source titles.
  narrow_items <- endsWith(p$item_layout, "_narrow")
  if (narrow_items) par(family = "Liberation Sans Narrow")
  words <- rownames(data$x)
  steps <- vapply(seq_along(words), function(i) name_tracking(words[i], item_size[i]), numeric(1))
  measured <- vapply(seq_along(item_size), function(i) {
    label_metrics(rownames(data$x)[i], item_size[i], item_face[i])
  }, c(width = 0, height = 0))
  measured["width", ] <- measured["width", ] + (nchar(words) - 1L) * steps
  # em height includes unused ascender and descender space. Use the device
  # cap height for single-line labels, reserving more for descending glyphs.
  body_height <- pmax(.79 * item_size,
                      measured["height", ] * ifelse(grepl("[gjpqy]", rownames(data$x)), 1, .83))
  item_half <- angle_pad(body_height + p$item_space_pt, label_r)
  # Reserve emphasis globally, including across pattern boundaries.
  drawn <- switch(p$label_mode, all = rep(TRUE, nrow(data$x)),
                  none = rep(FALSE, nrow(data$x)), item_high)
  if (p$label_mode == "fit") {
    for (j in items$item[!item_high[items$item]]) {
      sep <- abs(item_angle[j] - item_angle[drawn]) %% 360
      if (!any(pmin(sep, 360 - sep) < item_half[j] + item_half[drawn])) drawn[j] <- TRUE
    }
  }
  anchors <- label_r
  tangent <- numeric(length(anchors))
  aligned <- startsWith(p$item_layout, "aligned")
  bounds <- page_limit(item_angle, center, size, .5 * measured["height", ] + 1)
  if (startsWith(p$item_layout, "aligned_fit") && sum(drawn) > 1L) {
    tangent[drawn] <- fit_radial_names(rownames(data$x)[drawn], item_angle[drawn],
      label_r[drawn], measured["width", drawn], item_size[drawn], item_face[drawn],
      p$item_upright, p$item_space_pt, steps[drawn])
  } else if (!aligned && any(drawn)) {
    anchors[drawn] <- pack_item_rays(item_angle[drawn], item_half[drawn], measured["width", drawn],
                                   label_r[drawn], bounds[drawn], p$item_row_gap_pt,
                                   paired = p$item_layout %in% c("paired", "paired_narrow"))
  } else if (sum(drawn) > 1L) {
    # Check the last-to-first interval too. Report predicted crowding without
    # changing the set of labels or the explicit single-row layout.
    indices <- which(drawn)
    indices <- indices[order(item_angle[indices] %% 360)]
    following <- c(indices[-1L], indices[1L])
    pitch <- (item_angle[following] - item_angle[indices]) %% 360
    tight <- sum(pitch + 1e-8 < item_half[indices] + item_half[following])
    if (tight > 0L) {
      warning(sprintf(paste0("Single-row layout: %d gaps below the requested text clearance. ",
                             "Check the reference rows and try aligned_fit for optical spacing."), tight))
    }
  }
  item_end <- anchors + measured["width", ]
  if (any(drawn & item_end > bounds)) {
    warning(sprintf("%d item labels near the edge. Allow another %.1f pt radially.",
                    sum(drawn & item_end > bounds), max(item_end[drawn] - bounds[drawn])))
  }
  direction_colors <- ink(palette, p$track_opacity)
  for (g in seq_along(layout$groups)) {
    rows <- layout$groups[[g]]
    i <- which(!s$source)[g]
    if (p$show_grid) {
      span <- items$width[items$sector == i]
      a <- grid_angle[rows] - .5 * span * (1 - p$cell_gap)
      b <- grid_angle[rows] + .5 * span * (1 - p$cell_gap)
      for (j in seq_along(rows)) {
        band(a[j], b[j], base, grid_top, p$grid_color,
             border(p$grid_border_pt, p$grid_border_color), p$grid_border_pt)
      }
    }
    pattern <- data$x[rows[1], ]
    if (p$show_tracks) {
      for (lane in seq_len(k)) {
        pos <- if (p$tracks_outside_in) lane else k + 1L - lane
        top <- outer - radius * (pos - 1) * (p$track_width + p$track_gap)
        index <- lane + k * as.integer(pattern[lane] < 0)
        fill <- if (pattern[lane] == 0) p$inactive_fill else direction_colors[index]
        if (identical(fill, "transparent")) next
        band(start[i], end[i], top - radius * p$track_width, top, fill,
             border(p$track_border_pt, p$track_border_color), p$track_border_pt)
      }
    }
  }
  # Paint from inner to outer so adjacent radial rows remain distinct
  # editable objects when a PDF viewer reconstructs lines for selection.
  ordered <- items$item[drawn[items$item]]
  ordered <- ordered[order(anchors[ordered], seq_along(ordered))]
  for (j in ordered) {
    label(item_angle[j], anchors[j], rownames(data$x)[j], item_size[j],
          item_col[j], item_face[j], p$item_upright, tangent[j], steps[j])
  }
  if (narrow_items) par(family = p$font_family)
  if (p$show_marks) {
    # A common annotation track has one inset from the projected rim.
    # A long name in another sector does not need clearance under this mark.
    annotations <- list()
    for (g in seq_along(layout$groups)) {
      rows <- layout$groups[[g]]
      mark <- data$mark[rows[1L]]
      if (!nzchar(mark)) next
      mid <- mean(range(item_angle[rows]))
      extent <- angle_pad(p$mark_pt + p$mark_clearance_pt, min(label_r[rows]))
      candidates <- unique(c(mid, item_angle[rows])) + p$mark_shift_deg
      mark_width <- label_metrics(mark, p$mark_pt, p$mark_face)["width"]
      rays <- point(candidates)
      start_r <- outer / sqrt(Re(rays)^2 + (aspect * Im(rays))^2) + p$item_pad_pt
      offsets <- vapply(seq_along(candidates), function(index) {
        angle <- candidates[index]
        sep <- abs(item_angle - angle) %% 360
        near <- drawn & pmin(sep, 360 - sep) < extent + item_half
        max(start_r[index] + p$mark_min_offset_pt, item_end[near]) + p$mark_pad_pt
      }, numeric(1))
      limits <- page_limit(candidates, center, size, .5 * p$mark_pt + 1)
      overflow <- pmax(0, offsets + mark_width - limits)
      best <- order(overflow, abs(candidates - candidates[1]), offsets)[1]
      annotations[[length(annotations) + 1L]] <- list(
        text = mark, angle = candidates[best], start = start_r[best],
        need = offsets[best] - start_r[best], room = limits[best] - start_r[best] - mark_width)
    }
    if (length(annotations)) {
      need <- vapply(annotations, function(x) x$need, numeric(1))
      room <- vapply(annotations, function(x) x$room, numeric(1))
      shared <- min(max(need), min(room))
      if (aligned && shared < max(need)) {
        warning("Insufficient room for a shared annotation band. Check the page edges and label widths.")
      }
      for (entry in annotations) {
        delta <- if (aligned) max(shared, entry$need) else entry$need
        if (delta > entry$room) warning(sprintf("Annotation near edge. Allow another %.1f pt.", delta - entry$room))
        label(entry$angle, entry$start + delta, entry$text, p$mark_pt,
              p$mark_color, p$mark_face, p$mark_upright)
      }
    }
  }
  banks <- list(which(s$source > 0 & s$source <= k), which(s$source > k))
  for (bank in banks) {
    tick_data <- list()
    for (i in bank) {
      id <- s$source[i]
      if (p$show_origins) {
        band(start[i], end[i], origin_base, origin_top, ink(palette[id], p$origin_opacity),
             border(p$origin_border_pt, p$grid_border_color), p$origin_border_pt)
      }
      if (!p$show_axis) next
      v <- s$extent[i]
      at <- if (p$major_step > 0) {
        if (v / p$major_step > 1000 || v / p$major_step * p$minor_divisions > 10000) {
          stop("Insufficient space for this many graduations. Increase major_step or use zero for automatic ticks.")
        }
        seq(0, v, by = p$major_step)
      } else {
        pretty(c(0, v), n = max(1L, floor(s$width[i] / 3)))
      }
      at <- at[at >= 0 & at <= v & at == floor(at)]
      step <- if (p$major_step > 0) p$major_step else if (length(at) > 1) diff(at)[1] else v
      axis_at <- function(a, extra = 0) {
        point(bearing_on_page(a), origin_top * ray_scale(a) + p$axis_gap_pt + extra)
      }
      z <- axis_at(seq(start[i], end[i], length.out = 60))
      lines(Re(z), Im(z), lwd = p$axis_line_pt * 4 / 3, col = p$axis_color, lend = "butt")
      if (p$minor_divisions > 1L) {
        fractions <- seq_len(floor(v * p$minor_divisions / step)) / p$minor_divisions
        minor <- fractions[fractions != floor(fractions)] * step
        if (length(minor)) {
          bearing <- start[i] + s$width[i] * minor / v
          rule(axis_at(bearing), axis_at(bearing, p$minor_length_pt),
               p$minor_line_pt, p$minor_color)
        }
      }
      a <- start[i] + s$width[i] * at / v
      rule(axis_at(a), axis_at(a, p$major_length_pt), p$major_line_pt, p$major_color)
      keep <- at != 0 | p$show_zero
      if (any(keep)) {
        tick_data[[length(tick_data) + 1L]] <- data.frame(
          angle = bearing_on_page(a[keep]), text = as.character(at[keep]))
      }
    }
    low <- bearing_on_page(start[bank[1]])
    high <- bearing_on_page(end[tail(bank, 1L)])
    bank_r <- origin_top * max(ray_scale(seq(start[bank[1]], end[tail(bank, 1L)], length.out = 65)))
    tick_r <- bank_r + p$axis_gap_pt + max(p$major_length_pt, p$minor_length_pt) + p$tick_pad_pt
    heading_r <- if (p$show_axis) tick_r else bank_r
    inner <- heading_r
    tick_angles <- tick_ends <- numeric()
    extent <- 0
    if (length(tick_data) && p$show_tick_labels) {
      ticks <- do.call(rbind, tick_data)
      # Two scales can restart closer than one numeral height. Keep the
      # exact ray and every requested value, including each origin's zero.
      widths <- vapply(ticks$text, function(value) {
        unname(label_metrics(value, p$tick_pt, p$tick_face)["width"])
      }, numeric(1))
      extent <- angle_pad(p$tick_pt + p$tick_space_pt, tick_r)
      limit <- page_limit(ticks$angle, center, size, p$tick_pt / 2 + 1)
      if (sum(widths) * 2 * extent > (high - low + 2 * extent) * max(limit - tick_r)) {
        stop("The requested tick labels cannot fit in this bank. Increase major_step or page size.")
      }
      row_r <- pack_item_rays(ticks$angle, rep(extent, nrow(ticks)), widths,
                              tick_r, limit, p$tick_space_pt + .6)
      tick_angles <- ticks$angle
      tick_ends <- row_r + widths
      heading_r <- max(tick_ends)
      if (any(row_r + widths > limit)) {
        warning("Axis labels approach the page edge. Check major_step and the page dimensions.")
      }
      for (j in order(row_r)) {
        label(ticks$angle[j], row_r[j], ticks$text[j], p$tick_pt, p$tick_color,
              p$tick_face, p$tick_upright)
      }
    }
    if (!p$show_titles) next
    heading_r <- heading_r + p$title_pad_pt
    # Preserve the physical type size. Use the same face for measuring and
    # drawing all runs in a heading, including any raised suffix.
    narrow_title <- p$title_face > 4L
    if (narrow_title) par(family = "Liberation Sans Narrow")
    title_style <- if (narrow_title) p$title_face - 4L else p$title_face
    headings <- lapply(titles[s$source[bank]], heading_runs, pt = p$title_pt, face = title_style)
    heights <- vapply(headings, function(x) x$height, numeric(1))
    half <- angle_pad(heights + p$title_space_pt, heading_r)
    ideal <- bearing_on_page((start[bank] + end[bank]) / 2) + p$title_shift_deg
    centers <- pack_arc(ideal, half, low + half, high - half)
    if (is.null(centers)) stop("Insufficient heading arc. Increase page size, or adjust the heading spacing. ",
                               "Fixed spans apply only with item_weight = 0.")
    distances <- rep(heading_r, length(bank))
    # Moving inwards requires a wider angular allowance. Retain the initial
    # layout if the bank is too tight, and report any actual overflow below.
    safe <- angle_pad(heights + p$title_space_pt, inner + p$title_pad_pt)
    reflow <- pack_arc(ideal, safe, low + safe, high - safe)
    if (!is.null(reflow) && length(tick_ends)) {
      widths <- vapply(headings, function(x) x$width, numeric(1))
      fit <- function(a) heading_distances(a, widths, heights, center, size, heading_r,
                                          inner, p$title_pad_pt, safe, tick_angles, tick_ends, extent)
      if (any(fit(centers) < heading_r)) {
        centers <- reflow
        distances <- fit(centers)
      }
    }
    for (j in seq_along(bank)) {
      edge_r <- distances[j] + headings[[j]]$width
      edge_xy <- point(centers[j], edge_r)
      pos <- center + c(Re(edge_xy), Im(edge_xy))
      if (any(pmin(pos, size - pos) < 1)) {
        warning(sprintf("Title %s near the page edge. Allow %.1f pt more radial space.",
                        titles[s$source[bank[j]]], max(0, 1 - min(pos, size - pos))))
      }
      paint_heading(headings[[j]], centers[j], distances[j], p$title_color, p$title_upright)
    }
    if (narrow_title) par(family = p$font_family)
  }
  invisible(drawn)
}

# Contract defaults, editable main defaults and a CLI patch share the same
# validation. No plotting or file creation occurs when this file is sourced.
read_plot_controls <- function(spec, overrides = list()) {
  rules <- spec$parameters
  keys <- vapply(rules, function(x) x$name, character(1))
  if (anyDuplicated(keys) || !is.list(overrides) || anyDuplicated(names(overrides)) ||
      (length(overrides) > 0 && is.null(names(overrides))) || !all(names(overrides) %in% keys)) {
    stop("Expected a named object of known controls without duplicates")
  }
  parameters <- setNames(lapply(rules, function(rule) rule$default), keys)
  parameters[names(overrides)] <- overrides
  for (rule in rules) {
    key <- rule$name
    value <- parameters[[key]]
    ok <- length(value) == 1 && !anyNA(value)
    if (rule$type %in% c("number", "integer")) {
      ok <- ok && is.numeric(value) && is.finite(value) &&
        value >= rule$range[[1]] && value <= rule$range[[2]]
      if (rule$type == "integer") ok <- ok && value == floor(value)
    } else if (rule$type == "boolean") {
      ok <- ok && is.logical(value)
    } else if (rule$type %in% c("colors", "titles")) {
      valid <- is.character(value) || (is.list(value) && is.null(names(value)) &&
        all(vapply(value, function(v) is.character(v) && length(v) == 1, logical(1))))
      value <- unlist(value, use.names = FALSE)
      ok <- valid && length(value) == length(spec$source_keys) &&
        !anyNA(value) && all(nzchar(trimws(value)))
      parameters[[key]] <- value
    } else {
      ok <- ok && is.character(value) && nzchar(trimws(value))
    }
    if (!is.null(rule$choices)) ok <- ok && value %in% unlist(rule$choices)
    if (!ok) stop("Invalid control: ", key)
    if (rule$type %in% c("color", "colors")) grDevices::col2rgb(value)
  }
  parameters
}

write_chord_tables <- function(path, layout, data, drawn, p) {
  rows <- layout$items$item
  item_info <- data.frame(item = rownames(data$x), pattern = data$signature,
                          emphasis = data$emphasis, mark = data$mark,
                          n_links = rowSums(abs(data$x)), label_drawn = drawn,
                          data$x, check.names = FALSE, row.names = NULL)
  item_info$center_deg[rows] <- (90 - layout$items$angle) %% 360
  item_info$width_deg[rows] <- layout$items$width
  summary <- data.frame(source = colnames(data$x), positive_total = head(data$totals, ncol(data$x)),
                        negative_total = tail(data$totals, ncol(data$x)),
                        positive_visible = colSums(data$x > 0), negative_visible = colSums(data$x < 0),
                        body_aspect = p$body_aspect)
  edges <- layout$edge
  m <- ncol(data$x)
  s <- layout$sectors
  for (side in c("positive", "negative")) {
    ids <- seq_len(m) + if (side == "positive") 0L else m
    index <- match(ids, s$source)
    summary[[paste0(side, "_offset")]] <- data$offsets[ids]
    summary[[paste0(side, "_start_deg")]] <- (90 - s$start[index]) %% 360
    summary[[paste0(side, "_width_deg")]] <- ifelse(is.na(index), 0, s$width[index])
  }
  pins <- data.frame(source = colnames(data$x)[(edges$source - 1L) %% m + 1L],
                     sign = ifelse(edges$source <= m, 1L, -1L),
                     item = rownames(data$x)[edges$item],
                     source_start = edges$from, target_start = edges$to,
                     target_width = edges$to_width,
                     source_start_deg = edges$source_start_deg %% 360, source_width_deg = edges$source_width_deg,
                     target_start_deg = edges$target_start_deg %% 360, target_width_deg = edges$target_width_deg,
                     link_drawn = p$show_links)
  if (!is.null(edges$placement_rank)) pins$placement_rank <- edges$placement_rank
  # Keep allocated intervals even when display controls inset or hide the fill.
  for (side in c("source", "target")) {
    prop <- if (side == "source") p$link_origin_fill else p$link_target_fill
    a <- pins[[paste0(side, "_start_deg")]]
    width <- pins[[paste0(side, "_width_deg")]]
    pins[[paste0(side, "_fill_start_deg")]] <- (a + (1 - prop) * width / 2) %% 360
    pins[[paste0(side, "_fill_width_deg")]] <- prop * width
  }
  save_tab <- function(tbl, name) {
    write.table(tbl, file.path(path, name), sep = "\t", quote = FALSE,
                row.names = FALSE, fileEncoding = "UTF-8")
  }
  save_tab(item_info[rows, ], "preview.items.tsv")
  save_tab(summary, "preview.sources.tsv")
  save_tab(pins, "preview.links.tsv")
}

render_membership <- function(root, overrides = list()) {
  spec <- jsonlite::read_json(file.path(root, "backend_contract.json"), simplifyVector = FALSE)
  keys <- unlist(spec$source_keys, use.names = FALSE)
  p <- read_plot_controls(spec, overrides)
  if (ceiling(p$figure_width * p$dpi) * ceiling(p$figure_height * p$dpi) > 50000000) {
    stop("PNG exceeds 50 megapixels. Reduce export resolution.")
  }
  data <- read_membership(root, keys)
  palette <- c(p$positive_colors, p$negative_colors)
  titles <- c(p$positive_titles, p$negative_titles)
  anchor <- if (is.null(spec$bearing_anchor)) "center" else spec$bearing_anchor
  layout <- signed_chord_layout(data$x, c(p$positive_span, p$negative_span),
                                p$group_gap, p$source_gap, p$bearing, data$totals, p$item_weight,
                                data$offsets, anchor, data$edge_rank)
  stopifnot(nrow(layout$edge) == sum(abs(data$x)),
            all(abs(rowsum(layout$edge$to_width, layout$edge$item) - 1) < 1e-8))
  output <- file.path(root, "example_output")
  pending <- tempfile("chords-", tmpdir = root)
  if (!dir.create(pending)) stop("Cannot create temporary output")
  on.exit(unlink(pending, recursive = TRUE), add = TRUE)
  pdf_file <- file.path(pending, "preview.pdf")
  if (!capabilities("cairo")) stop("The signed membership renderer requires R with Cairo PDF support")
  grDevices::cairo_pdf(pdf_file, width = p$figure_width, height = p$figure_height,
                       family = p$font_family, bg = p$background_color, pointsize = 10)
  drawn <- tryCatch(plot_signed_layout(layout, data, p, palette, titles),
                    finally = grDevices::dev.off())
  # Both files derive from the same drawing. Vector paths and text stay
  # editable in the PDF. The bitmap uses the same glyph positions.
  bitmap <- pdftools::pdf_convert(pdf_file, format = "png", pages = 1L, dpi = p$dpi,
                                  filenames = file.path(gsub("%", "%%", pending, fixed = TRUE),
                                                        "proof-%d.%s"), verbose = FALSE)
  if (!file.rename(bitmap, file.path(pending, "preview.png"))) stop("PNG export failed")
  write_chord_tables(pending, layout, data, drawn, p)
  files <- basename(unlist(spec$required_outputs))
  if (!setequal(list.files(pending), files) || !all(file.size(file.path(pending, files)) > 0)) {
    stop("Incomplete output set")
  }
  if (!dir.exists(output) && !dir.create(output)) stop("Cannot create output directory")
  # Stage and validate the entire set first. Keep unrelated user files intact.
  backup <- file.path(pending, "previous")
  if (!dir.create(backup)) stop("Cannot stage previous output")
  done <- character()
  committed <- FALSE
  on.exit({
    if (!committed) {
      unlink(file.path(output, done))
      for (name in list.files(backup)) file.rename(file.path(backup, name), file.path(output, name))
    }
  }, add = TRUE, after = FALSE)
  for (name in files) {
    dest <- file.path(output, name)
    if (file.exists(dest) && (dir.exists(dest) || !file.rename(dest, file.path(backup, name)))) {
      stop("Cannot replace ", name)
    }
    if (!file.rename(file.path(pending, name), dest)) stop("Cannot publish ", name)
    done <- c(done, name)
  }
  committed <- TRUE
  message(sprintf("%d items, %d labels, %d links and %d direction groups",
                  nrow(data$x), sum(drawn), nrow(layout$edge), length(layout$groups)))
  first <- match(c(1L, 2L), ifelse(layout$sectors$source == 0, 0L,
                                  1L + as.integer(layout$sectors$source > length(keys))))
  bearings <- (90 - layout$sectors$start[first] + layout$source_degrees / 2) %% 360
  message(sprintf("Bank centres clockwise from north: %.3f and %.3f degrees (%s)",
                  bearings[1], bearings[2], if (p$item_weight > 0) "weighted" else "opposite"))
  message(sprintf("First source starts at %.3f degrees. Bank spans: %.3f and %.3f degrees.",
                  (90 - layout$sectors$start[1]) %% 360, layout$source_degrees[1], layout$source_degrees[2]))
  if (p$item_weight > 0) {
    degree <- sort(unique(rowSums(abs(data$x))))
    message(sprintf("Item-end total %.6g in source units. Check per-edge values against the source formula: %s",
                    p$item_weight, paste(sprintf("degree %d = %.6g", degree, p$item_weight / degree),
                                         collapse = ", ")))
  }
  invisible(list(parameters = p, layout = layout, labels = drawn))
}

run_membership <- function(root, defaults = list(), args = commandArgs(trailingOnly = TRUE)) {
  if (length(args)) {
    if (length(args) != 2L || args[1] != "--config") stop("Usage: Rscript plot.R [--config file.json]")
    if (!file.exists(args[2])) stop("Configuration file not found")
    options <- jsonlite::read_json(args[2], simplifyVector = FALSE)
    if (!is.list(options) || is.null(names(options)) || anyDuplicated(names(options))) {
      stop("Supply a JSON object of control overrides")
    }
    defaults[names(options)] <- options
  }
  render_membership(root, defaults)
}

if (sys.nframe() == 0) {
  entry <- sub("^--file=", "", grep("^--file=", commandArgs(FALSE), value = TRUE)[1L])
  run_membership(dirname(normalizePath(entry, mustWork = TRUE)))
}
