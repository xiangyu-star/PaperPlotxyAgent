# Ordered sampling of signed set memberships. Keep every eligible row, even
# when a displayed identifier occurs more than once. The caller owns the
# seed, inclusion rules, sample order, tail definition and interpretation.
signed_draw_counts <- function(pools, sizes, patterns, draws, sampling) {
  ids <- names(pools)
  m <- length(ids)
  if (!is.list(pools) || m < 2L || m > 10L || anyNA(ids) ||
      any(!nzchar(trimws(ids))) || anyDuplicated(ids) ||
      !all(vapply(pools, function(x) is.character(x) && length(x) > 0L &&
        !anyNA(x) && all(nzchar(trimws(x))), logical(1)))) {
    stop("Supply 2 to 10 named, ordered character vectors of eligible row IDs.")
  }
  if (!is.matrix(sizes) || !is.numeric(sizes) || !identical(rownames(sizes), ids) ||
      ncol(sizes) != 2L || !setequal(colnames(sizes), c("positive", "negative")) ||
      any(!is.finite(sizes)) || any(sizes < 0 | sizes != floor(sizes)) ||
      any(sizes > lengths(pools))) {
    stop("Use source rows in pool order and integer positive/negative sizes in draw order.")
  }
  if (!is.matrix(patterns) || !is.numeric(patterns) || !identical(colnames(patterns), ids) ||
      !nrow(patterns) || any(!patterns %in% -1:1) || any(rowSums(abs(patterns)) == 0L) ||
      anyDuplicated(patterns, MARGIN = 1L)) {
    stop("Use distinct, nonempty -1/0/1 patterns with source columns in pool order.")
  }
  if (!identical(sampling, "separate") && !identical(sampling, "disjoint")) {
    stop("Choose separate draws or one disjoint draw for each source.")
  }
  separate <- sampling == "separate"
  if (!separate && any(rowSums(sizes) > lengths(pools))) stop("Disjoint sample exceeds its pool.")
  if (!is.numeric(draws) || length(draws) != 1L || !is.finite(draws) ||
      draws < 1 || draws != floor(draws) || draws > 50000 ||
      as.double(draws) * nrow(patterns) > 2e7 || sum(lengths(pools)) > 2e6) {
    stop("Check replicate count and matrix size. Run contiguous batches with a single seed.")
  }

  # Reserve consecutive slots for repeated hits on a key. The kth hit in
  # one source pairs only with the kth hit of that key in another source.
  keys <- unique(unlist(pools, use.names = FALSE))
  indexes <- lapply(pools, match, table = keys)
  mult <- Reduce(pmax, lapply(indexes, tabulate, nbins = length(keys)))
  capacity <- mult * if (separate) 2L else 1L
  offset <- cumsum(capacity) - capacity
  nslots <- sum(capacity)
  weights <- as.integer(3^(seq_len(m) - 1L))
  direction <- match(colnames(sizes), c("positive", "negative"))
  signs <- lapply(seq_len(m), function(j) rep.int(direction * weights[j], sizes[j, ]))
  which_bin <- 1L + as.integer((patterns + 3L * (patterns < 0L)) %*% weights)
  nbins <- 3L^m
  result <- matrix(0L, nrow = draws, ncol = nrow(patterns),
                   dimnames = list(NULL, rownames(patterns)))
  for (i in seq_len(draws)) {
    code <- integer(nslots)
    for (j in seq_len(m)) {
      index <- indexes[[j]]
      n <- length(index)
      chosen <- if (separate) {
        c(sample.int(n, sizes[j, 1L]), sample.int(n, sizes[j, 2L]))
      } else sample.int(n, sum(sizes[j, ]))
      if (!length(chosen)) next
      hit <- index[chosen]
      # Stable integer ordering retains the within-source encounter order.
      ord <- order(hit, method = "radix")
      sorted <- hit[ord]
      pos <- seq_along(sorted)
      slot <- offset[sorted] + pos - cummax(pos * !duplicated(sorted)) + 1L
      code[slot] <- code[slot] + signs[[j]][ord]
    }
    result[i, ] <- tabulate(code + 1L, nbins = nbins)[which_bin]
  }
  result
}
