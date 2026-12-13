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
