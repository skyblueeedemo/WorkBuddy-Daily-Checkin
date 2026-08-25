# 打包用的校准入口：pyinstaller 把本文件打成「控制台 exe」，
# 运行时直接调用 main.teach()。与 main.py（无控制台领取 exe）共用同一份逻辑与 calib.json。
import main

if __name__ == "__main__":
    main.teach()
