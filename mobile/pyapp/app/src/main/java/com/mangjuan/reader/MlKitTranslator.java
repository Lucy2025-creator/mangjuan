package com.mangjuan.reader;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Rect;

import com.google.android.gms.tasks.Tasks;
import com.google.mlkit.nl.translate.TranslateLanguage;
import com.google.mlkit.nl.translate.Translation;
import com.google.mlkit.nl.translate.Translator;
import com.google.mlkit.nl.translate.TranslatorOptions;
import com.google.mlkit.vision.common.InputImage;
import com.google.mlkit.vision.text.Text;
import com.google.mlkit.vision.text.TextRecognition;
import com.google.mlkit.vision.text.TextRecognizer;
import com.google.mlkit.vision.text.japanese.JapaneseTextRecognizerOptions;
import com.google.mlkit.vision.text.korean.KoreanTextRecognizerOptions;
import com.google.mlkit.vision.text.latin.TextRecognizerOptions;

import org.json.JSONArray;
import org.json.JSONObject;
import org.json.JSONTokener;

import java.io.BufferedReader;
import java.io.File;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.util.ArrayList;
import java.util.List;

/**
 * 端侧翻译：ML Kit 文字识别（日/英/韩，离线）+ ML Kit 翻译（离线神经模型，日→中、英→中、韩→中）。
 *
 * 输出格式和原来 Ollama 视觉模型的返回保持一致：
 *   {"lines":[{"jp":"原文","zh":"译文","box":[左,上,右,下]}]}
 * 坐标归一化到 0～1000，和 translation.py 里的 box 约定一致。
 *
 * 全程在手机上跑，不需要电脑、不需要网络（语言包首次下载后即可离线）。
 */
public final class MlKitTranslator {
    private static Context context;
    private static final int MAX_SIDE = 1600;

    private MlKitTranslator() {
    }

    public static void init(Context ctx) {
        context = ctx.getApplicationContext();
    }

    public static boolean isReady() {
        return context != null;
    }

    private static String languageCode(String source) {
        if (source == null) {
            return TranslateLanguage.JAPANESE;
        }
        switch (source) {
            case "en":
                return TranslateLanguage.ENGLISH;
            case "ko":
                return TranslateLanguage.KOREAN;
            default:
                return TranslateLanguage.JAPANESE;
        }
    }

    private static TextRecognizer recognizer(String source) {
        if ("ko".equals(source)) {
            return TextRecognition.getClient(new KoreanTextRecognizerOptions.Builder().build());
        }
        if ("en".equals(source)) {
            return TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS);
        }
        return TextRecognition.getClient(new JapaneseTextRecognizerOptions.Builder().build());
    }

    private static Bitmap load(String path) {
        BitmapFactory.Options bounds = new BitmapFactory.Options();
        bounds.inJustDecodeBounds = true;
        BitmapFactory.decodeFile(path, bounds);
        int longest = Math.max(bounds.outWidth, bounds.outHeight);
        int sample = 1;
        while (longest / sample > MAX_SIDE) {
            sample *= 2;
        }
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inSampleSize = sample;
        options.inPreferredConfig = Bitmap.Config.ARGB_8888;
        return BitmapFactory.decodeFile(path, options);
    }

    /** 预下载语言包（首次翻译也可自动触发，但预先下载体验更好）。 */
    public static String downloadModels(String languages) {
        if (context == null) {
            return "{\"ok\":false,\"error\":\"未初始化\"}";
        }
        JSONObject out = new JSONObject();
        try {
            String[] codes = (languages == null || languages.isEmpty() ? "ja,en,ko" : languages).split(",");
            JSONArray done = new JSONArray();
            for (String code : codes) {
                String trimmed = code.trim();
                if (trimmed.isEmpty()) {
                    continue;
                }
                TranslatorOptions options = new TranslatorOptions.Builder()
                        .setSourceLanguage(languageCode(trimmed))
                        .setTargetLanguage(TranslateLanguage.CHINESE)
                        .build();
                Translator translator = Translation.getClient(options);
                try {
                    Tasks.await(translator.downloadModelIfNeeded(), 180, java.util.concurrent.TimeUnit.SECONDS);
                    done.put(trimmed);
                } finally {
                    translator.close();
                }
            }
            out.put("ok", true);
            out.put("downloaded", done);
        } catch (Throwable error) {
            try {
                out.put("ok", false);
                out.put("error", String.valueOf(error.getMessage() == null ? error : error.getMessage()));
            } catch (Throwable ignored) {
            }
        }
        return out.toString();
    }

    /**
     * 识别 + 翻译一张图。返回 JSON 字符串（与 translation.py 的 lines 结构一致）。
     */
    public static String translatePage(String imagePath, String source) {
        if (context == null) {
            return "{\"error\":\"端侧翻译未初始化\"}";
        }
        File file = new File(imagePath);
        if (!file.exists() || file.length() == 0) {
            return "{\"error\":\"图片不存在\"}";
        }
        Bitmap bitmap = null;
        TextRecognizer textRecognizer = null;
        Translator translator = null;
        try {
            bitmap = load(imagePath);
            if (bitmap == null) {
                return "{\"error\":\"图片解码失败\"}";
            }
            int width = bitmap.getWidth();
            int height = bitmap.getHeight();

            textRecognizer = recognizer(source);
            Text recognized = Tasks.await(
                    textRecognizer.process(InputImage.fromBitmap(bitmap, 0)),
                    60, java.util.concurrent.TimeUnit.SECONDS);

            List<String> texts = new ArrayList<>();
            List<int[]> boxes = new ArrayList<>();
            for (Text.TextBlock block : recognized.getTextBlocks()) {
                for (Text.Line line : block.getLines()) {
                    String content = line.getText() == null ? "" : line.getText().trim();
                    if (content.length() < 1) {
                        continue;
                    }
                    Rect box = line.getBoundingBox();
                    if (box == null) {
                        box = block.getBoundingBox();
                    }
                    if (box == null) {
                        continue;
                    }
                    texts.add(content);
                    boxes.add(new int[]{
                            clamp(box.left * 1000 / Math.max(1, width)),
                            clamp(box.top * 1000 / Math.max(1, height)),
                            clamp(box.right * 1000 / Math.max(1, width)),
                            clamp(box.bottom * 1000 / Math.max(1, height))
                    });
                }
            }
            if (texts.isEmpty()) {
                return "{\"lines\":[]}";
            }

            // 3.9.12：优先用 Google 翻译（质量明显好于端侧 NMT）；失败再回退 ML Kit。
            // 一次请求带全部行，保留换行，避免 18 次串行请求拖慢翻页。
            String[] google = googleTranslate(texts, source);
            if (google != null && google.length == texts.size()) {
                return encodeLines(texts, google, boxes, "google");
            }

            TranslatorOptions options = new TranslatorOptions.Builder()
                    .setSourceLanguage(languageCode(source))
                    .setTargetLanguage(TranslateLanguage.CHINESE)
                    .build();
            translator = Translation.getClient(options);
            Tasks.await(translator.downloadModelIfNeeded(), 180, java.util.concurrent.TimeUnit.SECONDS);

            String[] fallback = new String[texts.size()];
            for (int index = 0; index < texts.size(); index++) {
                String original = texts.get(index);
                String translated;
                try {
                    translated = Tasks.await(translator.translate(original), 30,
                            java.util.concurrent.TimeUnit.SECONDS);
                } catch (Throwable failed) {
                    translated = original;
                }
                fallback[index] = translated == null ? original : translated;
            }
            return encodeLines(texts, fallback, boxes, "mlkit");
        } catch (Throwable error) {
            JSONObject out = new JSONObject();
            try {
                out.put("error", "端侧识别失败：" + (error.getMessage() == null ? error : error.getMessage()));
            } catch (Throwable ignored) {
            }
            return out.toString();
        } finally {
            if (textRecognizer != null) {
                textRecognizer.close();
            }
            if (translator != null) {
                translator.close();
            }
            if (bitmap != null) {
                bitmap.recycle();
            }
        }
    }

    private static String[] googleTranslate(List<String> texts, String source) {
        HttpURLConnection connection = null;
        try {
            StringBuilder payload = new StringBuilder();
            for (int i = 0; i < texts.size(); i++) {
                if (i > 0) {
                    payload.append('\n');
                }
                payload.append(texts.get(i));
            }
            String sl = ("en".equals(source) || "ko".equals(source) || "ja".equals(source)) ? source : "auto";
            String endpoint = "https://translate.googleapis.com/translate_a/single"
                    + "?client=gtx&sl=" + URLEncoder.encode(sl, "UTF-8")
                    + "&tl=" + URLEncoder.encode("zh-CN", "UTF-8")
                    + "&dt=t&q=" + URLEncoder.encode(payload.toString(), "UTF-8");
            connection = (HttpURLConnection) new URL(endpoint).openConnection();
            connection.setConnectTimeout(8000);
            connection.setReadTimeout(12000);
            connection.setRequestProperty("User-Agent", "MangjuanTranslate/1.0");
            if (connection.getResponseCode() != 200) {
                return null;
            }
            StringBuilder raw = new StringBuilder();
            try (BufferedReader reader = new BufferedReader(
                    new InputStreamReader(connection.getInputStream(), "UTF-8"))) {
                String line;
                while ((line = reader.readLine()) != null) {
                    raw.append(line);
                }
            }
            JSONArray root = new JSONArray(raw.toString());
            JSONArray segments = root.optJSONArray(0);
            if (segments == null) {
                return null;
            }
            StringBuilder translated = new StringBuilder();
            for (int i = 0; i < segments.length(); i++) {
                JSONArray segment = segments.optJSONArray(i);
                if (segment != null) {
                    translated.append(segment.optString(0, ""));
                }
            }
            String[] parts = translated.toString().split("\n", -1);
            return parts.length == texts.size() ? parts : null;
        } catch (Throwable ignored) {
            return null;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    private static String encodeLines(List<String> texts, String[] translations,
                                      List<int[]> boxes, String engine) {
        try {
            JSONArray lines = new JSONArray();
            for (int index = 0; index < texts.size(); index++) {
                JSONObject row = new JSONObject();
                row.put("jp", texts.get(index));
                String zh = translations[index];
                row.put("zh", zh == null || zh.trim().isEmpty() ? texts.get(index) : zh.trim());
                JSONArray box = new JSONArray();
                for (int value : boxes.get(index)) {
                    box.put(value);
                }
                row.put("box", box);
                lines.put(row);
            }
            JSONObject out = new JSONObject();
            out.put("lines", lines);
            out.put("engine", engine);
            return out.toString();
        } catch (Throwable error) {
            return "{\"error\":\"译文编码失败\"}";
        }
    }

    private static int clamp(int value) {
        return Math.max(0, Math.min(1000, value));
    }
}
