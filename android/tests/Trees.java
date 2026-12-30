package @APP_PACKAGE@.assets;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.TreeMap;
import java.util.stream.Stream;
import java.util.zip.ZipEntry;
import java.util.zip.ZipOutputStream;

/** Small packages and directory trees for the tests. */
final class Trees
{
  private Trees() {}

  /** Arguments alternate between names and contents. */
  static File zip(File file, String... entries) throws IOException
  {
    try (ZipOutputStream out = new ZipOutputStream(new FileOutputStream(file)))
    {
      for (int i = 0; i < entries.length; i += 2)
      {
        out.putNextEntry(new ZipEntry(entries[i]));
        out.write(entries[i + 1].getBytes(StandardCharsets.UTF_8));
        out.closeEntry();
      }
    }
    return file;
  }

  static void write(File root, String name, String content) throws IOException
  {
    File file = new File(root, name);
    file.getParentFile().mkdirs();
    Files.write(file.toPath(), content.getBytes(StandardCharsets.UTF_8));
  }

  /** All files but the manifest, with their contents. */
  static Map<String, String> read(File root) throws IOException
  {
    Map<String, String> files = new TreeMap<>();
    try (Stream<Path> paths = Files.walk(root.toPath()))
    {
      for (Path path : (Iterable<Path>) paths.filter(Files::isRegularFile)::iterator)
      {
        String name = root.toPath().relativize(path).toString();
        if (!name.equals(AssetManifest.FILE_NAME))
          files.put(name, new String(Files.readAllBytes(path), StandardCharsets.UTF_8));
      }
    }
    return files;
  }

  static Map<String, String> map(String... entries)
  {
    Map<String, String> map = new TreeMap<>();
    for (int i = 0; i < entries.length; i += 2)
      map.put(entries[i], entries[i + 1]);
    return map;
  }
}
