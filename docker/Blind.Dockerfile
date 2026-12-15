FROM python:3.12-slim-bookworm
ENV DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
RUN sed -i 's|http://|https://|g' /etc/apt/sources.list.d/debian.sources && apt-get -o Acquire::Retries=2 update && apt-get install -y --no-install-recommends git curl unzip ca-certificates && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt scipy matplotlib pandas openpyxl seaborn nbconvert ipykernel lxml svgwrite cairosvg biopython
RUN apt-get update && apt-get install -y --no-install-recommends chromium libcairo2 fonts-liberation fonts-noto-cjk pandoc r-base-core r-cran-jsonlite r-cran-rmarkdown r-cran-knitr r-cran-ggplot2 r-cran-png r-cran-ragg r-cran-circlize r-cran-readxl r-cran-pdftools r-cran-base64enc r-cran-svglite && ln -s /usr/bin/chromium /usr/local/bin/google-chrome && rm -rf /var/lib/apt/lists/*
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/* && useradd -u 10001 -M -d /tmp/home worker
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng poppler-utils && rm -rf /var/lib/apt/lists/*
USER 10001:10001
RUN python -c "from PIL import Image, ImageDraw, ImageFont; im=Image.new('RGB',(400,110),'white'); ImageDraw.Draw(im).text((10,8),'Figure 89',font=ImageFont.truetype('LiberationSans-Regular.ttf',54),fill='black'); im.save('/tmp/ocr.png')" && tesseract /tmp/ocr.png stdout --psm 7 | grep -q '89' && pdftotext -v && rm /tmp/ocr.png

# Prepare common Bioconductor model dependencies before a read-only trial.
# Match Debian bookworm's R 4.2 / Bioconductor 3.16. Use the upstream source
# releases only for packages not provided by the distribution.
USER root
RUN apt-get -o Acquire::Retries=2 update && apt-get -o Acquire::Retries=2 install -y --no-install-recommends \
    r-bioc-deseq2 r-bioc-edger r-bioc-limma r-cran-emdbook r-cran-rcppeigen g++ make \
    && rm -rf /var/lib/apt/lists/*
RUN cd /tmp && \
    (curl --retry 2 -fsSL https://cran.r-project.org/src/contrib/RcppNumerical_0.7-0.tar.gz -o RcppNumerical.tar.gz || \
     curl --retry 2 -fsSL https://cran.r-project.org/src/contrib/Archive/RcppNumerical/RcppNumerical_0.7-0.tar.gz -o RcppNumerical.tar.gz) && \
    curl --retry 2 -fsSL https://bioconductor.org/packages/3.16/bioc/src/contrib/apeglm_1.20.0.tar.gz -o apeglm.tar.gz && \
    echo '6e3717669ecbf3ed10fee3919630cd4899d6f534fee0ad9fedb9d4b006034e81  RcppNumerical.tar.gz' | sha256sum -c - && \
    echo 'a165ccf63b034fc9c43faea851cc9e65dc84fd1c80a2e04c698d9371f2f162c2  apeglm.tar.gz' | sha256sum -c - && \
    printf 'CXXFLAGS=-O1 -g0 -Wno-ignored-attributes\nCXX14FLAGS=-O1 -g0 -Wno-ignored-attributes\n' > /tmp/Makevars && \
    R_MAKEVARS_USER=/tmp/Makevars R CMD INSTALL RcppNumerical.tar.gz apeglm.tar.gz && \
    rm RcppNumerical.tar.gz apeglm.tar.gz Makevars
USER 10001:10001
RUN Rscript --vanilla -e 'stopifnot(all(vapply(c("DESeq2","apeglm","edgeR","limma"), requireNamespace, logical(1), quietly=TRUE)))'

# Keep R's standard recommended statistical libraries in the read-only runtime.
USER root
RUN apt-get -o Acquire::Retries=2 update && apt-get -o Acquire::Retries=2 install -y --no-install-recommends r-recommended && rm -rf /var/lib/apt/lists/*
USER 10001:10001
RUN Rscript --vanilla -e 'stopifnot(all(vapply(c("survival","cluster","Matrix","mgcv","boot"), requireNamespace, logical(1), quietly=TRUE)))'

# Use Debian's coherent ggplot2 stack instead of upgrading R packages inside each job.
USER root
RUN apt-get -o Acquire::Retries=2 update && \
    apt-get -o Acquire::Retries=2 install -y --no-install-recommends \
    r-cran-ape r-cran-patchwork r-cran-cowplot r-cran-ggrepel r-cran-ggridges \
    r-cran-ggforce r-cran-ggsignif r-bioc-complexheatmap \
    r-cran-gridgraphics r-cran-lazyeval r-cran-tidyr r-cran-dplyr r-cran-purrr r-cran-fs \
    && rm -rf /var/lib/apt/lists/*

# Pin extensions compatible with R 4.2, ggplot2 3.4 and Bioconductor 3.16.
# Only distribution packages and verified upstream source enter the image.
RUN <<'SHELL'
set -eu
cd "$(mktemp -d)"
install_source() {
    file="$1.tar.gz"
    digest="$2"
    case "$1" in
        treeio_*|ggtree_*|ggtreeExtra_*)
            url="https://bioconductor.org/packages/3.16/bioc/src/contrib/$file"
            ;;
        *)
            url="https://cloud.r-project.org/src/contrib/Archive/${1%_*}/$file"
            ;;
    esac
    curl -fsSL --retry 2 --connect-timeout 12 --max-time 60 "$url" -o "$file"
    echo "$digest  $file" | sha256sum -c -
    R CMD INSTALL --no-docs "$file"
    rm "$file"
}
install_source yulab.utils_0.1.0 ef4fa9fc7e5fd458f84e0337cd08fd66961cb18be4508c59aa480d715e1fba10
install_source ggfun_0.1.3 89232ea73b7bcf3262ce4f66c7f6d05b00c5c79927c9c16d3ba8f816332669ca
install_source ggplotify_0.1.1 33385d1caa185ff98983a117e9a6949844e4a2d1b0067ea668ad6763a0b68ef4
install_source aplot_0.2.2 c7f163fb0010e3a2d742f79d5a220cbfa5be2a40ae577ac56c422f2f59fe8b24
install_source ggnewscale_0.4.8 c7fefa6941ecbc789507e59be13fa96327fe2549681a938c43beb06ca22a9700
install_source tidytree_0.4.6 dba909ba767283fa76795a67e048ff1c8cd339c7e44f64c9698c70ecb3d92292
install_source treeio_1.22.0 892283d09694dd4cc7111118647612d1f2fcd2b730bab1c7a5301de54f2288f6
install_source ggtree_3.6.2 bdca865db5cfc5b4aa89f62e185b31d3f1de87658609a7bfe9e0769895c1f69c
install_source ggtreeExtra_1.8.1 46b229e45fb0db4c6b16a0319e9fc3562e50c58fb07c4532bd457eb4259d7269
SHELL
USER 10001:10001
RUN Rscript --vanilla - <<'RS'
packages <- c("patchwork", "cowplot", "ggrepel", "ggridges", "ggforce", "ggsignif", "ComplexHeatmap", "circlize")
stopifnot(all(vapply(packages, requireNamespace, logical(1), quietly = TRUE)))
suppressPackageStartupMessages({
    library(ggplot2)
    library(ggtree)
    library(ggtreeExtra)
})
tree <- ape::read.tree(text = "((a:1,b:1):1,c:2);")
tips <- data.frame(id = tree$tip.label, value = 1:3)
p <- ggtree(tree) + ggnewscale::new_scale_fill() +
    geom_fruit(data = tips, geom = geom_tile, mapping = aes(y = id, x = 1, fill = value))
layers <- ggplot_build(p)$data
tiles <- layers[[length(layers)]]
stopifnot(nrow(tiles) == 3, length(unique(tiles$y)) == 3, length(unique(tiles$fill)) == 3)
out <- tempfile(fileext = ".pdf")
pdf(out, width = 4, height = 4)
print(p)
links <- circlize::chordDiagram(matrix(1:4, 2))
circlize::circos.clear()
ComplexHeatmap::draw(ComplexHeatmap::Heatmap(matrix(1:4, 2)))
dev.off()
stopifnot(nrow(links) == 4, file.size(out) > 0)
RS

# Use packaged R table and statistical annotation helpers in the read-only
# worker. This also avoids compiling transitive packages inside a case.
USER root
RUN apt-get -o Acquire::Retries=2 update && \
    apt-get -o Acquire::Retries=2 install -y --no-install-recommends \
    r-cran-data.table r-cran-rstatix r-cran-readr r-cran-openxlsx r-cran-xml2 && \
    rm -rf /var/lib/apt/lists/*
USER 10001:10001
RUN Rscript --vanilla - <<'RS'
packages <- c("data.table", "rstatix", "readr", "openxlsx", "circlize", "xml2")
stopifnot(all(vapply(packages, requireNamespace, logical(1), quietly = TRUE)))
items <- list(y = data.frame(p = c(.8, .04)), x = data.frame(p = .001))
bound <- data.table::rbindlist(items, idcol = "source")
marked <- rstatix::add_significance(as.data.frame(bound), "p")
stopifnot(identical(marked$source, c("y", "y", "x")), marked$p.signif[1L] == "ns",
          marked$p.signif[2L] == "*", nrow(marked) == 3L)
book <- tempfile(fileext = ".xlsx")
openxlsx::write.xlsx(data.frame(x = c(2, 8)), book)
stopifnot(identical(readxl::read_excel(book)$x, c(2, 8)))
unlink(book)
RS
