"""GPXファイルの解析。

軌跡（トラックポイント）と地名ウェイポイントを読み込み、
各スポットへの到着時刻（JST）を軌跡から推定する。

ヤマレコで地名を付与したGPXは、地名が <wpt> タグ、または
トラックポイントの name として入っているため、両方を拾う。
"""

from dataclasses import dataclass, field
import re

import gpxpy
import pandas as pd
import pytz

JST = pytz.timezone("Asia/Tokyo")

# 座標がこの距離（度）未満のスポットは同一とみなす（往復時の重複除去）
DUPLICATE_THRESHOLD_DEG = 0.0001


@dataclass
class Waypoint:
    """地名スポット（GPX上のウェイポイント）"""

    name: str
    lat: float          # GPX上の実際の座標（到着時刻の算出に使用済み）
    lon: float
    arrival_time: str = ""  # 'YYYY-MM-DD HH:MM:SS' (JST)
    # 地図への表示と時刻テキストへの掲載は別々に切り替えられる。
    # 同じ場所を2度通った場合に、マーカーは1つだけにして
    # 通過時刻は両方残す、といった使い方ができる。
    show_on_map: bool = True
    show_in_text: bool = True
    # マーカーをドラッグで動かしたときの表示用座標（回転前の座標系）。
    # Noneなら実際の座標に描画する。
    moved_lat: float | None = None
    moved_lon: float | None = None

    @property
    def plot_lat(self) -> float:
        """描画に使う緯度（移動していれば移動後）"""
        return self.lat if self.moved_lat is None else self.moved_lat

    @property
    def plot_lon(self) -> float:
        """描画に使う経度（移動していれば移動後）"""
        return self.lon if self.moved_lon is None else self.moved_lon

    @property
    def is_moved(self) -> bool:
        return self.moved_lat is not None or self.moved_lon is not None

    def reset_position(self):
        """マーカー位置をGPX上の実際の座標に戻す"""
        self.moved_lat = None
        self.moved_lon = None


@dataclass
class GpxData:
    """解析済みGPXデータ"""

    track: pd.DataFrame  # columns: latitude, longitude, elevation, time, time_jst_str
    waypoints: list[Waypoint] = field(default_factory=list)
    title: str = ""  # GPXのメタデータ／トラック名（山行タイトル。無ければ空）

    # 距離・標高を計算するための軌跡。軌跡を「整える」と、見た目のための
    # ならしで角が丸まり、線の長さが実際より短くなる。そのため描画用の
    # track とは別に、ならす前のものをここに持つ。整えていないときは None。
    stats_track: pd.DataFrame | None = None

    @property
    def measure_track(self) -> pd.DataFrame:
        """距離・標高を計算するときに使う軌跡。"""
        return self.track if self.stats_track is None else self.stats_track


def _clean_spot_name(name: str) -> str:
    """スポット名から [かな] などの角括弧部分を除去する"""
    return re.sub(r"\s*\[.*?\]", "", name).strip()


def _merge_duplicates_first(waypoints: list[Waypoint],
                            threshold: float = DUPLICATE_THRESHOLD_DEG) -> list[Waypoint]:
    """座標が近いスポットは最初の一つだけ残す（往復ルートで行きのみ採用）"""
    uniq: list[Waypoint] = []
    for wp in waypoints:
        is_dup = any(
            ((wp.lat - u.lat) ** 2 + (wp.lon - u.lon) ** 2) ** 0.5 < threshold
            for u in uniq
        )
        if not is_dup:
            uniq.append(wp)
    return uniq


def nearest_track_index(track: pd.DataFrame, lat: float, lon: float):
    """軌跡上で指定座標に最も近い点の添字を返す"""
    dist = ((track["latitude"] - lat) ** 2 +
            (track["longitude"] - lon) ** 2).pow(0.5)
    return dist.idxmin()


def make_waypoint_at(data: GpxData, lat: float, lon: float,
                     name: str) -> Waypoint:
    """地図上の指定位置にスポットを作る（手動追加用）。

    座標は軌跡上の最も近い点に吸着させる。こうすると到着時刻が
    実際に通った時刻になり、マーカーも軌跡の上に乗るので、
    GPXから読み込んだスポットと同じ扱いになる。
    """
    track = data.track
    idx = nearest_track_index(track, lat, lon)
    # 行ごと取り出す (track.loc[idx]) と、pandas が全列の型をそろえようとする。
    # 'time' 列の時間帯は gpxpy が作ったもので、pytz のものと比べられずに
    # 落ちることがあるため、必要な列だけを個別に読む。
    stamp = track.at[idx, "time_jst_str"] if "time_jst_str" in track.columns else ""
    return Waypoint(
        name=name,
        lat=float(track.at[idx, "latitude"]),
        lon=float(track.at[idx, "longitude"]),
        arrival_time="" if pd.isna(stamp) else str(stamp),
    )


def sort_by_arrival(waypoints: list[Waypoint]) -> list[int]:
    """到着時刻の早い順に並べたときの、元の添字の並びを返す。

    時刻が無いスポットは末尾に置き、その中では元の順序を保つ。
    添字を返すのは、呼び出し側がラベル位置の対応も
    つけ直せるようにするため。
    """
    return sorted(
        range(len(waypoints)),
        key=lambda i: (waypoints[i].arrival_time == "",
                       waypoints[i].arrival_time, i),
    )


def parse_gpx(gpx_path: str) -> GpxData:
    """GPXファイルを解析して軌跡とウェイポイント（到着時刻付き）を返す。

    Raises:
        ValueError: 軌跡ポイントが1つも含まれない場合
    """
    with open(gpx_path, "r", encoding="utf-8") as f:
        gpx = gpxpy.parse(f)

    points = []
    for track in gpx.tracks:
        for segment in track.segments:
            for point in segment.points:
                points.append({
                    "latitude": point.latitude,
                    "longitude": point.longitude,
                    "elevation": point.elevation,
                    "time": point.time,
                })

    if not points:
        raise ValueError("GPXに軌跡ポイントが含まれていません")

    df = pd.DataFrame(points)

    if df["time"].notna().any():
        df["time_jst"] = pd.to_datetime(df["time"]).dt.tz_convert(JST)
        df["time_jst_str"] = df["time_jst"].dt.strftime("%Y-%m-%d %H:%M:%S")
    else:
        df["time_jst_str"] = ""

    waypoints: list[Waypoint] = []

    # <wpt> タグ（ヤマレコの地名付与はここに入る）
    for wpt in gpx.waypoints:
        if wpt.name:
            waypoints.append(Waypoint(
                name=_clean_spot_name(wpt.name),
                lat=wpt.latitude,
                lon=wpt.longitude,
            ))

    # トラックポイント内の name 属性
    for track in gpx.tracks:
        for segment in track.segments:
            for point in segment.points:
                if getattr(point, "name", None):
                    waypoints.append(Waypoint(
                        name=_clean_spot_name(point.name),
                        lat=point.latitude,
                        lon=point.longitude,
                    ))

    waypoints = _merge_duplicates_first(waypoints)

    # 各スポットの到着時刻 = 軌跡上で最も近いポイントの時刻
    for wp in waypoints:
        wp.arrival_time = df.loc[
            nearest_track_index(df, wp.lat, wp.lon), "time_jst_str"]

    # 山行タイトル: メタデータ名 → トラック名 の順で拾う
    title = (getattr(gpx, "name", None) or "").strip()
    if not title:
        for track in gpx.tracks:
            if getattr(track, "name", None):
                title = track.name.strip()
                break

    return GpxData(track=df, waypoints=waypoints, title=title)


def format_waypoint_times(waypoints: list[Waypoint]) -> str:
    """スポット到着時刻の一覧テキスト（動画説明欄などへのコピペ用）。

    時刻テキストへの掲載を外したスポットは含めない。
    """
    lines = []
    n = 0
    for wp in waypoints:
        if not wp.show_in_text:
            continue
        n += 1
        time_str = wp.arrival_time[-8:] if wp.arrival_time else "--:--:--"
        lines.append(f"{n}. {wp.name}：{time_str}")
    return "\n".join(lines)
