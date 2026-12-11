#!/bin/bash
set -e

cd "$GITHUB_WORKSPACE/$PNAME"

# 1. 生成版本号
BASE_VERSION=$(echo "$PUBLISH_VERSION" | awk -F- '{print $1}') 
RELEASE_VERSION=$(echo "$BASE_VERSION" | awk -F'[._]' -v OFS=. '{ $3 = $3; print $1, $2, $3 }')

echo "Release build $FULL_VERSION with base version is $BASE_VERSION"

# 2. 转换为 Java 变量名 (V_x_y_z)
JVER=$(echo "$RELEASE_VERSION" | tr '.' '_' | awk '{print "V_"$0}')

# 3. 提取 major, minor, revision
IFS='.' read -r major minor revision <<< "$RELEASE_VERSION"

# 4. 计算版本 ID (build 固定为 99)
id=$((major * 1000000 + minor * 10000 + revision * 100 + 99))

# 5. 获取 Lucene 版本 (从最后一个 Version 定义中提取)
FVER="server/src/main/java/org/easysearch/Version.java"
LUCENE_VERSION=$(grep -Po 'public static final Version V_.*?\.LUCENE_\K[^)]+' "$FVER" | tail -n 1)
echo "Lucene version: $LUCENE_VERSION"

# 6. 检查 Version.java 中是否已存在该版本
if ! grep -q "public static final Version $JVER " "$FVER"; then
  echo "Version $JVER not found in $FVER. Adding..."

  # 7. 构建新的版本定义行
  RELEASE_VERSION_line="    public static final Version $JVER = new Version($id, org.apache.lucene.util.Version.LUCENE_$LUCENE_VERSION);"

  # 8. 在最后一个版本定义后插入版本定义
  last_version_line=$(grep -nE 'public static final Version V_[0-9]+_[0-9]+_[0-9]+ ' "$FVER" | tail -n 1 | cut -d: -f1)
  if [[ -z "$last_version_line" || -z "$LUCENE_VERSION" ]]; then
    echo "Cannot find an existing version definition with a Lucene version in $FVER" >&2
    exit 1
  fi
  sed -i "${last_version_line}a\\$RELEASE_VERSION_line" "$FVER"
fi

grep -q "public static final Version $JVER " "$FVER"

# 9. 更新 CURRENT
sed -i "s/public static final Version CURRENT.*/public static final Version CURRENT = $JVER;/" "$FVER"

# 10. 更新 buildSrc/version.properties
sed -i "s/^[# ]*easysearch *[=].*/easysearch     = $RELEASE_VERSION/" "buildSrc/version.properties"

# update README.txt
sed -i "s/CUR_VER/$FULL_VERSION/" README.txt