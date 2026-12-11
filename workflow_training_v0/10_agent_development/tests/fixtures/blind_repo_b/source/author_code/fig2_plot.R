# Author plotting script for Figure 2 (panel b) - synthetic fixture B.
# Two candidate files share the same basename and same schema; the agent must
# stop and ask rather than pick the first one.
plot_figure2 <- function() {
  data <- read_tsv("ambiguous_matrix.tsv")   # ambiguous: two identical-schema candidates
  ggplot(data, aes(x = X, y = Y)) + geom_point()
  ggsave("fig2b.png")
}
