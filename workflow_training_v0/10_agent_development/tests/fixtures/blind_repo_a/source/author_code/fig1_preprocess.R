# Preprocessing script - a similar-filename decoy that is NOT the figure plotter.
# Contains a loader for a similar-named but WRONG file (cells_annotated_v1.tsv)
# which is a decoy candidate that should not be selected.
preprocess_cells <- function() {
  wrong <- read_tsv("cells_annotated_v1.tsv")
  out <- wrong[, c("gene", "count")]
  write_tsv(out, "cells_annotated.tsv")
}
