[app]
title = Backtest Lab
package.name = backtestlab
package.domain = org.example
source.dir = .
source.include_exts = py,png,jpg,kv,atlas,csv,json
version = 1.0.0
requirements = python3==3.11.5,hostpython3==3.11.5,kivy==2.3.1,numpy,pandas,plyer,requests,urllib3,idna,charset-normalizer,certifi
fullscreen = 0

android.api = 33
android.minapi = 24
android.build_tools_version = 34.0.0
android.archs = arm64-v8a
android.accept_sdk_license = True
android.permissions = INTERNET,READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE
android.sdk_path = /home/runner/android-sdk
