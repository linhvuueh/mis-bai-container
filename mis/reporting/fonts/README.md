# Font cho file PDF báo cáo (story 8.3 phần B)

`mis/reporting/export.py` nhúng hai font này vào file PDF xuất báo cáo, để in đủ dấu
tiếng Việt (font chuẩn của PDF không có dấu chồng).

| File | Nguồn |
|---|---|
| `DejaVuSans.ttf` | DejaVu Fonts 2.37, thư mục `ttf/` |
| `DejaVuSans-Bold.ttf` | DejaVu Fonts 2.37, thư mục `ttf/` |
| `LICENSE` | DejaVu Fonts 2.37, file `LICENSE` (giấy phép Bitstream Vera / Arev, cho phép phân phối kèm phần mềm) |

Tải ngày 07/12/2026 từ bản phát hành chính thức:
<https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.tar.bz2>
(sha256 của file nén: `fa9ca4d13871dd122f61258a80d01751d603b4d3ee14095d65453b4e846e17d7`).

sha256 của từng file:

- `DejaVuSans.ttf`: `7da195a74c55bef988d0d48f9508bd5d849425c1770dba5d7bfc6ce9ed848954`
- `DejaVuSans-Bold.ttf`: `e6476c1b80502924294eed40894c5b18e06c181444ca953e5334262df9c27724`

Không sửa font. Muốn đổi phiên bản thì tải lại từ bản phát hành chính thức, cập nhật
bảng trên và bảng Stack của spine.
