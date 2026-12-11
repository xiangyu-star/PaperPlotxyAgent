# Author plotting script for Figure 1 (panel a) - synthetic fixture A.
# The agent must discover this script, its function, and its data inputs on its own.
suppressMessages(library(ggplot2))

plot_figure1 <- function() {
  cells <- read_tsv("cells_annotated.tsv")            # required processed input 1
  meta  <- read.delim("metadata.tsv")                 # required processed input 2
  matrix <- read.table("final_matrix.tsv", header = TRUE)  # required, produced by recovery/build_matrix.R
  if (file.exists("optional_genes.txt")) {            # optional input (guarded)
    genes <- read.delim("optional_genes.txt")
  }
  p <- ggplot(cells, aes(x = X, y = Y, colour = cell_type)) + geom_point()
  ggsave("fig1a.png", p)
}
