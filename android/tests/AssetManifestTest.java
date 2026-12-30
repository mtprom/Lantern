package @APP_PACKAGE@.assets;

import static org.junit.Assert.*;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.HashMap;
import java.util.Map;

import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class AssetManifestTest
{
  @Rule public TemporaryFolder folder = new TemporaryFolder();
  private File mFile;

  @Before
  public void setUp()
  {
    mFile = new File(folder.getRoot(), AssetManifest.FILE_NAME);
  }

  private void write(String identity, String boot) throws Exception
  {
    Map<String, AssetManifest.Entry> files = new HashMap<>();
    files.put("assets/with space/ü.txt", new AssetManifest.Entry(0xffffffffL, 5));
    files.put("assets/b", new AssetManifest.Entry(0, 0));
    new AssetManifest(identity, boot, files).write(mFile);
  }

  @Test
  public void readsWhatItWrote() throws Exception
  {
    write("id 1", "boot-3");
    AssetManifest manifest = AssetManifest.read(mFile);
    assertEquals("id 1", manifest.identity);
    assertEquals("boot-3", manifest.boot);
    assertEquals(2, manifest.files.size());
    assertEquals(new AssetManifest.Entry(0xffffffffL, 5),
                 manifest.files.get("assets/with space/ü.txt"));
    assertEquals(1, folder.getRoot().list().length);
  }

  @Test
  public void isCurrentForTheSamePackageOnly() throws Exception
  {
    write("id1", "boot-3");
    assertTrue(AssetManifest.isCurrent(mFile, "id1", "boot-3"));
    assertFalse(AssetManifest.isCurrent(mFile, "id2", "boot-3"));
    assertFalse("not verified since the reboot", AssetManifest.isCurrent(mFile, "id1", "boot-4"));
    write("id1", "");
    assertTrue("verified for good", AssetManifest.isCurrent(mFile, "id1", "boot-9"));
    write("", "boot-3");
    assertFalse("unfinished", AssetManifest.isCurrent(mFile, "", "boot-3"));
  }

  @Test
  public void damagedFilesCountAsNone() throws Exception
  {
    write("id1", "boot-3");
    byte[] good = Files.readAllBytes(mFile.toPath());
    for (int length = 0; length < good.length - 1; ++length)
    {
      Files.write(mFile.toPath(), java.util.Arrays.copyOf(good, length));
      assertTrue("cut at " + length, AssetManifest.read(mFile).files.isEmpty());
    }
    Files.write(mFile.toPath(), "assets 1\nid\nverified\nzz 1 a\nend 1\n".getBytes(
                                    StandardCharsets.UTF_8));
    assertTrue(AssetManifest.read(mFile).files.isEmpty());
    assertTrue(mFile.delete());
    assertTrue(AssetManifest.read(mFile).files.isEmpty());
    assertFalse(AssetManifest.isCurrent(mFile, "id1", "boot-3"));
  }
}
