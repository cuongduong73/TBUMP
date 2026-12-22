# Kho đề trắc nghiệm

## Cài đặt (làm 1 lần)
1. Cài Python và Git.
2. Trên github.com tạo repository mới, **Public**, ví dụ `kho-de`, không tick thêm README.
3. Mở terminal ở nơi muốn đặt thư mục:

       git clone https://github.com/TEN-CUA-BAN/kho-de.git

4. Chép toàn bộ file trong `quiz-site` (kể cả file ẩn `.nojekyll`, `.gitignore`) vào thư mục `kho-de`, rồi:

       cd kho-de
       git add .
       git commit -m "Khoi tao"
       git branch -M main
       git push -u origin main

   Nếu Git hỏi tên/email: `git config --global user.name "..."` và `git config --global user.email "..."`.
5. Trên GitHub: Settings → Pages → Source: "Deploy from a branch" → Branch `main`, thư mục `/ (root)` → Save.

Địa chỉ web: `https://TEN-CUA-BAN.github.io/kho-de/`

## Đăng đề (mỗi lần)
- Windows: kéo file `.html` hoặc `.tex` thả lên `DANG-QUIZ.bat`, gõ tên hiển thị, Enter.
- macOS/Linux: `python3 publish.py`

Đăng lại cùng tên = cập nhật đề cũ.

    python publish.py --list
    python publish.py --remove "Tên đề"
