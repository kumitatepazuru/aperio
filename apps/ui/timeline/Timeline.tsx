import { v4 as uuidv4 } from "uuid";
import { useShallow } from "zustand/shallow";
import { DEFAULT_BLEND_MODE_ID } from "@aperio/shared";
import useStore, { getCurrentFrameCount } from "@aperio/ui/store";
import {
  useCallback,
  type RefCallback,
  useMemo,
  useRef,
  useState,
  type WheelEvent,
} from "react";
import useContentSize from "@/hooks/useContentSize";
import LayerItems from "./LayerItems";
import MultipleSelect from "./MultipleSelect";
import TimelineBaseUI from "./TimelineBaseUI";
import { TimelineContext } from "./TimelineContext";
import { useMergeRefs } from "@floating-ui/react";
import type { ItemStructure } from "native";
import type {TimelineContextValue} from "@aperio/plugin-sdk/timeline";

const ZoomLevels = [20, 10, 5, 2, 1, 0.5, 0.2, 0.1, 0.05, 0.02]; // フレームあたりのピクセル数

const GraduationPerFrames = [1, 2, 3, 10, 25, 50, 75, 150, 400, 800]; // ズームレベルごとの目盛りのフレーム数間隔

console.assert(
  ZoomLevels.length === GraduationPerFrames.length,
  "ZoomLevelsとgraduationPerFramesは同じ長さでなければなりません",
);

const LayerHeight = 32; // TODO: 設定で可変できるようにする
const LayerColumnWidth = 80;
const TopGraduationOverscanCount = 2;
const VerticalLineOverscanCount = 1;

const Timeline = () => {
  const [zoom, setZoom] = useState(1); // 1フレームあたりのピクセル数
  const [horizontalScroll, setHorizontalScroll] = useState(0);
  const { size, ref: contentRef } = useContentSize();
  const topScrollRef = useRef<HTMLDivElement | null>(null);
  const { timelineItems, setTimelineItems, setSelectedItemId } = useStore(
    useShallow((state) => ({
      timelineItems: state.timelineItems,
      setTimelineItems: state.setTimelineItems,
      setSelectedItemId: state.setSelectedItemId,
    })),
  );
  const maxVisibleFrames = useMemo(() => {
    return (
      Math.max(...timelineItems.map((item) => item.end), 0) +
      Math.floor(size.width / ZoomLevels[zoom])
    ); // 表示領域に収まるフレーム数を余裕を持って計算
  }, [size.width, timelineItems, zoom]);
  const graduationInterval = useMemo(() => GraduationPerFrames[zoom], [zoom]);
  const maxVisibleLayers = useMemo(() => {
    // 表示するレイヤー数は要素いっぱいまたは最大レイヤー番号+5のどちらか大きい方
    return Math.max(
      ...timelineItems.map((item) => item.layer + 5),
      Math.ceil(size.height / LayerHeight),
    );
  }, [size.height, timelineItems]);

  const visibleGraduationIndices = useMemo(() => {
    const visibleTimelineWidth = Math.max(0, size.width - LayerColumnWidth);
    const visibleStartPx = horizontalScroll;
    const visibleEndPx = visibleStartPx + visibleTimelineWidth;
    const graduationStepPx = graduationInterval * ZoomLevels[zoom];
    const graduationCount = Math.ceil(maxVisibleFrames / graduationInterval);

    if (graduationStepPx <= 0 || graduationCount <= 0) {
      return [];
    }

    const startIndexForTop = Math.max(
      0,
      Math.floor(visibleStartPx / graduationStepPx) -
        TopGraduationOverscanCount,
    );
    const endExclusiveIndexForTop = Math.min(
      graduationCount,
      Math.ceil(visibleEndPx / graduationStepPx) +
        TopGraduationOverscanCount +
        1,
    );

    return Array.from(
      {
        length: Math.max(0, endExclusiveIndexForTop - startIndexForTop),
      },
      (_, index) => startIndexForTop + index,
    );
  }, [
    graduationInterval,
    horizontalScroll,
    maxVisibleFrames,
    size.width,
    zoom,
  ]);

  const visibleVerticalLineIndices = useMemo(() => {
    if (ZoomLevels[zoom] < 10) {
      return [];
    }

    if (visibleGraduationIndices.length === 0) {
      return [];
    }

    const firstIndex = Math.max(
      0,
      visibleGraduationIndices[0] - VerticalLineOverscanCount,
    );
    const lastIndex =
      visibleGraduationIndices[visibleGraduationIndices.length - 1] +
      VerticalLineOverscanCount;

    return Array.from(
      { length: Math.max(0, lastIndex - firstIndex + 1) },
      (_, index) => firstIndex + index,
    );
  }, [visibleGraduationIndices, zoom]);

  const contentWidth = maxVisibleFrames * ZoomLevels[zoom];
  const totalScrollableWidth = LayerColumnWidth + contentWidth;

  const timelineContext = useMemo<TimelineContextValue>(
    () => ({
      zoom,
      zoomLevels: ZoomLevels,
      zoomLevelPxPerFrame: ZoomLevels[zoom],
      setZoom,
      horizontalScroll,
      maxVisibleLayers,
      layerHeight: LayerHeight,
      contentWidth,
      graduationInterval,
      visibleGraduationIndices,
      visibleVerticalLineIndices,
    }),
    [
      zoom,
      horizontalScroll,
      maxVisibleLayers,
      contentWidth,
      graduationInterval,
      visibleGraduationIndices,
      visibleVerticalLineIndices,
    ],
  );

  const handleTopScroll = () => {
    if (!topScrollRef.current) return;
    setHorizontalScroll(topScrollRef.current.scrollLeft);
  };

  const handleBodyWheel = (event: WheelEvent<HTMLDivElement>) => {
    if (!topScrollRef.current) return;

    if (event.ctrlKey) {
      const zoomDelta = event.deltaY > 0 ? 1 : -1;
      setZoom((currentZoom) => {
        const nextZoom = currentZoom + zoomDelta;
        return Math.max(0, Math.min(ZoomLevels.length - 1, nextZoom));
      });
      return;
    }

    const horizontalDelta =
      event.deltaX !== 0 ? event.deltaX : event.shiftKey ? event.deltaY : 0;

    if (horizontalDelta === 0) return;

    topScrollRef.current.scrollLeft += horizontalDelta;
    setHorizontalScroll(topScrollRef.current.scrollLeft);
  };

  // コンテキストメニューの表示
  const contextMenuRef = useCallback<RefCallback<HTMLDivElement>>(
    (elem) => {
      if (!elem) return;

      const handleContextMenu = (event: MouseEvent) => {
        event.preventDefault();
        window.main.openContextMenu("timeline");
      };

      elem.addEventListener("contextmenu", handleContextMenu);

      const removeAddObjectListener = window.main.onAddObject(
        async (objName, type) => {
          console.log("Add object from context menu:", objName);

          const structure = await window.events.requestNew(objName, {});
          const defaultParams: Record<string, unknown> = {};
          structure.structure.forEach((param) => {
            if (param.type === "Font") {
              defaultParams[param.id] = { family: null, weight: 400 };
              return;
            } else if (param.type === "File") {
              defaultParams[param.id] = [];
            } else {
              defaultParams[param.id] = param.defaultValue;
            }
          });

          const currentFrame = await getCurrentFrameCount();

          const endFrame = currentFrame + (structure.durationFrames || 0);
          let layer = 0;
          // 追加するアイテムのレイヤーは、現在のアイテムと重ならない最も低いレイヤーにする
          while (
            timelineItems.some(
              (item) =>
                item.layer === layer &&
                ((currentFrame >= item.start && currentFrame < item.end) ||
                  (endFrame > item.start && endFrame <= item.end) ||
                  (currentFrame <= item.start && endFrame >= item.end)),
            )
          ) {
            layer++;
          }

          const newBaseItem = {
            id: uuidv4(),
            layer,
            start: currentFrame,
            end: endFrame,
            min: structure.minFrame,
            max: structure.maxFrame,
            object: {
              id: uuidv4(),
              name: objName,
              displayName: structure.displayName,
              parameters: defaultParams,
            },
            effects: [],
          };
          if (type === "Video") {
            const newItem: ItemStructure = {
              ...newBaseItem,
              type,
              x: 0,
              y: 0,
              scale: [100.0, 100.0],
              rotation: 0.0,
              alpha: 100.0,
              blendMode: DEFAULT_BLEND_MODE_ID,
            };
            setTimelineItems([...timelineItems, newItem]);
          } else {
            const newItem: ItemStructure = {
              ...newBaseItem,
              type,
              volume: 100.0,
              pan: 0.0,
            };
            setTimelineItems([...timelineItems, newItem]);
          }

          setSelectedItemId(newBaseItem.id);
        },
      );

      return () => {
        elem.removeEventListener("contextmenu", handleContextMenu);
        removeAddObjectListener();
      };
    },
    [setSelectedItemId, setTimelineItems, timelineItems],
  );

  return (
    <div className="h-full p-2 overflow-hidden">
      <div
        ref={topScrollRef}
        className="h-4 overflow-x-scroll overflow-y-hidden"
        onScroll={handleTopScroll}
      >
        <div style={{ width: totalScrollableWidth, height: 1 }} />
      </div>

      <div
        ref={useMergeRefs([contentRef, contextMenuRef])}
        className="h-[calc(100%-1rem)] overflow-x-hidden overflow-y-scroll"
        onWheel={handleBodyWheel}
      >
        <TimelineContext.Provider value={timelineContext}>
          <TimelineBaseUI>
            <MultipleSelect
              zoomLevelPxPerFrame={ZoomLevels[zoom]}
              layerHeight={LayerHeight}
            />
            <LayerItems
              zoomLevelPxPerFrame={ZoomLevels[zoom]}
              graduationInterval={graduationInterval}
              layerHeight={LayerHeight}
            />
          </TimelineBaseUI>
        </TimelineContext.Provider>
      </div>
    </div>
  );
};

export default Timeline;
