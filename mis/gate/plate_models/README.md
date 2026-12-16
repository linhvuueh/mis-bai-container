# Mô hình đọc biển số

`mis/gate/plate_reader.py` dùng ba file ONNX ở thư mục này để tìm và đọc biển số trên ảnh cổng. Mô hình
chạy ngay trong MIS bằng `onnxruntime` trên CPU; ảnh không rời máy chủ và không có gì tải về lúc chạy.

| File | Việc | Nguồn | sha256 |
|---|---|---|---|
| `yolo-v9-t-384-license-plates-end2end.onnx` | tìm biển, ảnh 384×384 | [open-image-models](https://github.com/ankandrew/open-image-models/releases/tag/assets) | `888397b96d761c89db40bc9c305838e8652660f5e282c2cadebbe8d2951a77a8` |
| `yolo-v9-t-640-license-plates-end2end.onnx` | tìm biển, ảnh 640×640 | [open-image-models](https://github.com/ankandrew/open-image-models/releases/tag/assets) | `c3c1026ca7d0585dd88084d68182dd897113712fa734ae1557ca70174440c076` |
| `cct_s_v2_global.onnx` | đọc chữ trên biển, có Việt Nam trong dữ liệu huấn luyện | [fast-plate-ocr](https://github.com/ankandrew/fast-plate-ocr) (release `arg-plates`) | `384bbbd2cea3ef54761d3df70822ef3a349ee1a112aeafddbe0e3ba06bc6e47b` |

Cả ba do ankandrew công bố theo giấy phép MIT. MIS không huấn luyện lại mô hình nào.

Thay mô hình: đổi file, sửa tên và kích thước đầu vào trong `plate_reader.py`, sửa bảng trên, chạy lại
`mis/gate/tests/test_plate_reader.py`.
