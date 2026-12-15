# Preparation only. Use the original final edge order, including any invisible
# self rows that reserve the unconnected part of a source. Never source a paper
# script just to inspect the ordering. Supply a locally verified data frame.
native_chord_order <- function(edges, link.sort, link.decreasing, self.link = 2L) {
  stopifnot(is.data.frame(edges), ncol(edges) == 4L, nrow(edges) > 1L,
            is.logical(link.sort), length(link.sort) %in% 1:2, !anyNA(link.sort),
            is.logical(link.decreasing), length(link.decreasing) %in% 1:2,
            !anyNA(link.decreasing), self.link == 2L)
  names(edges) <- c("from", "to", "value1", "value2")
  edges$from <- as.character(edges$from)
  edges$to <- as.character(edges$to)
  stopifnot(!anyNA(edges), all(nzchar(edges$from)), all(nzchar(edges$to)),
            !anyDuplicated(edges[c("from", "to")]),
            is.numeric(edges$value1), is.numeric(edges$value2),
            all(is.finite(edges$value1)), all(is.finite(edges$value2)),
            all(edges$value1 > 0), all(edges$value2 > 0))
  visible <- edges$from != edges$to
  src <- edges$from[visible]
  dst <- edges$to[visible]
  stopifnot(any(visible), !any(src %in% dst), all(edges$from %in% src),
            length(unique(edges$value1[visible])) == 1L,
            all(vapply(split(edges$value2[visible], dst), function(z) length(unique(z)) == 1L, TRUE)))
  # Preserve the caller's device and avoid writing an accidental Rplots.pdf.
  grDevices::pdf(NULL)
  on.exit(grDevices::dev.off(), add = TRUE)
  placed <- suppressMessages(circlize::chordDiagramFromDataFrame(
    edges, plot = FALSE, grid.col = "#666666", col = "#666666",
    link.sort = link.sort, link.decreasing = link.decreasing,
    self.link = self.link, link.visible = visible))
  if (nrow(placed) != nrow(edges) || !all(placed$rn == edges$from & placed$cn == edges$to)) {
    stop("The native routine changed edge identity. Check reduction and self links.")
  }
  x <- placed[visible, , drop = FALSE]
  # A single placement rank can encode both ends only when their local
  # sorted orders are compatible. Check every position, not just the first.
  unit <- x$value1[1L]
  left <- (x$x1 - x$value1) / unit
  right <- x$x2 / x$value2 - 1
  offset <- ave(left, src, FUN = min)
  agrees <- function(rank) {
    positions <- function(id) ave(rank, id, FUN = function(r) order(order(r)) - 1L)
    all(abs(positions(src) - (left - offset)) < 1e-7,
        abs(positions(dst) - right) < 1e-7)
  }
  priority <- seq_along(src)
  if (agrees(priority)) {
    paint <- "rank"
  } else if (agrees(rev(priority))) {
    priority <- rev(priority)
    paint <- "reverse_rank"
  } else {
    stop("No common forward or reverse priority. Retain the native layout.")
  }
  list(links = data.frame(from = src, to = dst, placement_rank = priority,
                          source_start = left, target_fraction = right * x$value2 /
                            ave(x$value2, dst, FUN = sum)),
       leading_offsets = tapply(left, src, min), input_paint_order = paint,
       library_version = as.character(utils::packageVersion("circlize")))
}
