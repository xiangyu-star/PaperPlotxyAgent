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
