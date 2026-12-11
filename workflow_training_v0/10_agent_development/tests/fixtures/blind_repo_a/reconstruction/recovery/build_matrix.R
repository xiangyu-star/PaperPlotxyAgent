# Deterministic transform: builds final_matrix.tsv from raw matrix.
# Produces the input consumed by fig1_plot.R. This is the equivalence source.
build_final_matrix <- function() {
  raw <- read.table("raw_matrix.tsv", header = TRUE)
  out <- raw[, c("X", "Y", "cell_type")]
  write_tsv(out, "final_matrix.tsv")
}
