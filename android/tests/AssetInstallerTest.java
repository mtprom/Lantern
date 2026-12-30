package @APP_PACKAGE@.assets;

import static org.junit.Assert.*;

import java.io.File;
import java.io.RandomAccessFile;
import java.nio.file.Files;
import java.util.Arrays;
import java.util.Collections;
import java.util.Map;
import java.util.Random;

import org.junit.Before;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;

public class AssetInstallerTest
{
  @Rule public TemporaryFolder folder = new TemporaryFolder();
  private File mRoot;
  private File mManifest;
  private File mV1;
  private File mV2;

  private static final Map<String, String> TREE1 =
      Trees.map("assets/a.py", "print(1)", "assets/dir/b.txt", "same", "assets/old/c.txt", "gone");
  private static final Map<String, String> TREE2 =
      Trees.map("assets/a.py", "print(2)", "assets/dir/b.txt", "same", "assets/new/d.txt", "new");

  @Before
  public void setUp() throws Exception
  {
    mRoot = new File(folder.getRoot(), "apk");
    mManifest = new File(mRoot, AssetManifest.FILE_NAME);
    mV1 = zip("v1.apk", TREE1);
    mV2 = zip("v2.apk", TREE2);
  }

  private File zip(String name, Map<String, String> tree) throws Exception
  {
    String[] entries = new String[tree.size() * 2 + 2];
    int i = 0;
    for (Map.Entry<String, String> item : tree.entrySet())
    {
      entries[i++] = item.getKey();
      entries[i++] = item.getValue();
    }
    entries[i++] = "classes.dex";
    entries[i] = "code";
    return Trees.zip(new File(folder.getRoot(), name), entries);
  }

  private AssetInstaller install(File apk, String identity, String boot) throws Exception
  {
    AssetInstaller installer = new AssetInstaller(apk, mRoot, identity, boot, 3);
    installer.install();
    assertTrue(new AssetInstaller(apk, mRoot, identity, boot, 3).isCurrent());
    return installer;
  }

  @Test
  public void installsAndDoesNothingTheSecondTime() throws Exception
  {
    AssetInstaller first = install(mV1, "1", "b1");
    assertEquals(TREE1, Trees.read(mRoot));
    assertEquals(3, first.getFilesWritten());
    assertEquals(100, first.getPercent());
    assertEquals(0, install(mV1, "1", "b1").getFilesWritten());
  }

  @Test
  public void updateWritesOnlyWhatChanged() throws Exception
  {
    install(mV1, "1", "b1");
    File same = new File(mRoot, "assets/dir/b.txt");
    assertTrue(same.setLastModified(1000000));
    AssetInstaller update = install(mV2, "2", "b1");
    assertEquals(TREE2, Trees.read(mRoot));
    assertEquals(2, update.getFilesWritten());
    assertEquals(1, update.getFilesKept());
    assertEquals(1000000, same.lastModified());
    assertFalse(new File(mRoot, "assets/old").exists());
  }

  @Test
  public void downgradeIsNoticed() throws Exception
  {
    install(mV2, "2", "b1");
    install(mV1, "1", "b1");
    assertEquals(TREE1, Trees.read(mRoot));
  }

  @Test
  public void replacesATreeOfStockKodi() throws Exception
  {
    // An empty stamp, a leftover, and a file that looks right but was never verified
    Trees.write(mRoot, ".unpacked", "");
    Trees.write(mRoot, "assets/leftover", "x");
    Trees.write(mRoot, "assets/a.py", "print(X)");
    assertEquals(3, install(mV1, "1", "b1").getFilesWritten());
    assertEquals(TREE1, Trees.read(mRoot));
  }

  @Test
  public void filesAndDirectoriesCanSwapPlaces() throws Exception
  {
    Trees.write(mRoot, "assets/a.py/inner", "x");
    Trees.write(mRoot, "assets/dir", "a file");
    install(mV1, "1", "b1");
    assertEquals(TREE1, Trees.read(mRoot));
  }

  @Test
  public void repairsDamageAfterAReboot() throws Exception
  {
    install(mV1, "1", "b1");
    // What a power cut leaves: right size, wrong content, and an empty file
    Trees.write(mRoot, "assets/a.py", "\0\0\0\0\0\0\0\0");
    Trees.write(mRoot, "assets/dir/b.txt", "");
    assertFalse(new AssetInstaller(mV1, mRoot, "1", "b2", 3).isCurrent());
    assertEquals(2, install(mV1, "1", "b2").getFilesWritten());
    assertEquals(TREE1, Trees.read(mRoot));
  }

  @Test
  public void verifiesOnlyOnce() throws Exception
  {
    install(mV1, "1", "b1");
    assertEquals(0, install(mV1, "1", "b2").getFilesWritten());
    assertTrue(new AssetInstaller(mV1, mRoot, "1", "b3", 3).isCurrent());
  }

  @Test
  public void damagedPackageLeavesNoUsableTree() throws Exception
  {
    // Large enough to hit the data of the stored file and not a header
    char[] text = new char[300000];
    Random random = new Random(1);
    for (int i = 0; i < text.length; ++i)
      text[i] = (char) ('!' + random.nextInt(90));
    File apk = Trees.zip(new File(folder.getRoot(), "bad.apk"), "assets/a", new String(text),
                         "assets/b", "b");
    try (RandomAccessFile file = new RandomAccessFile(apk, "rw"))
    {
      file.seek(150000);
      file.write(new byte[64]);
    }
    try
    {
      new AssetInstaller(apk, mRoot, "1", "b1", 3).install();
      fail();
    }
    catch (AssetInstaller.InstallException e)
    {
      assertEquals(AssetInstaller.Reason.PACKAGE_DAMAGED, e.reason);
    }
    assertFalse(new AssetInstaller(apk, mRoot, "1", "b1", 3).isCurrent());
    assertTrue("the package is not deleted", apk.exists());
  }

  @Test
  public void missingPackage() throws Exception
  {
    try
    {
      new AssetInstaller(new File("/nonexistent"), mRoot, "1", "b1", 3).install();
      fail();
    }
    catch (AssetInstaller.InstallException e)
    {
      assertEquals(AssetInstaller.Reason.PACKAGE_MISSING, e.reason);
    }
  }

  /**
   * An update is interrupted after some files were written, and a third package follows whose file
   * has the checksum the first manifest listed. Skipping it would leave the content of the second.
   */
  @Test
  public void interruptedUpdateFollowedByAnotherPackage() throws Exception
  {
    install(mV1, "1", "b1");

    // The state in the middle of the update to V2: the manifest was reduced, a.py written
    AssetManifest full = AssetManifest.read(mManifest);
    File broken = Trees.zip(new File(folder.getRoot(), "broken.apk"), "assets/a.py", "print(2)",
                            "assets/dir/b.txt", "same", "assets/new", "x");
    // A directory that cannot be replaced by the file stops the update half way
    interrupt(broken);
    AssetManifest partial = AssetManifest.read(mManifest);
    assertEquals("", partial.identity);
    assertFalse(partial.files.containsKey("assets/a.py"));
    assertTrue(partial.files.containsKey("assets/dir/b.txt"));
    assertTrue(full.files.containsKey("assets/a.py"));

    install(mV1, "1", "b1");
    assertEquals(TREE1, Trees.read(mRoot));
  }

  /** Runs an update whose last file fails its checksum. */
  private void interrupt(File apk) throws Exception
  {
    byte[] bytes = Files.readAllBytes(apk.toPath());
    // Change the checksum of the last entry in the central directory, at offset 16 of its record
    int last = lastIndexOf(bytes, new byte[] {'P', 'K', 1, 2});
    bytes[last + 16] ^= 1;
    Files.write(apk.toPath(), bytes);
    try
    {
      new AssetInstaller(apk, mRoot, "2", "b1", 1).install();
      fail();
    }
    catch (AssetInstaller.InstallException e)
    {
      assertEquals(AssetInstaller.Reason.PACKAGE_DAMAGED, e.reason);
    }
    assertEquals("print(2)", Trees.read(mRoot).get("assets/a.py"));
  }

  private static int lastIndexOf(byte[] data, byte[] what)
  {
    for (int i = data.length - what.length; i >= 0; --i)
      if (Arrays.equals(Arrays.copyOfRange(data, i, i + what.length), what))
        return i;
    throw new AssertionError();
  }

  /** Kills a process at random moments of installs and updates and checks what it leaves. */
  @Test
  public void survivesBeingKilled() throws Exception
  {
    Random random = new Random(42);
    String[][] trees = {new String[1200], new String[1200]};
    for (int i = 0; i < 600; ++i)
    {
      String same = "file " + i + " " + random.nextLong();
      for (int v = 0; v < 2; ++v)
      {
        trees[v][2 * i] = "assets/d" + (i % 20) + "/f" + i;
        trees[v][2 * i + 1] = i % 3 == 0 ? same : (i + "-" + v + same).substring(0, 12);
      }
    }
    File[] apks = {Trees.zip(new File(folder.getRoot(), "k0.apk"), trees[0]),
                   Trees.zip(new File(folder.getRoot(), "k1.apk"), trees[1])};

    int killed = 0;
    for (int round = 0; round < 12; ++round)
    {
      int v = random.nextInt(2);
      Process process =
          new ProcessBuilder(System.getProperty("java.home") + "/bin/java", "-Xshare:auto", "-cp",
                             System.getProperty("java.class.path"),
                             AssetInstallerTest.class.getName(), apks[v].getPath(),
                             mRoot.getPath(), "k" + v)
              .redirectError(new File("/dev/null"))
              .start();
      assertEquals('r', process.getInputStream().read());
      Thread.sleep(random.nextInt(40));
      if (process.isAlive())
        ++killed;
      process.destroyForcibly().waitFor();

      // Whatever claims to be good has to be
      for (Map.Entry<String, AssetManifest.Entry> item :
           AssetManifest.read(mManifest).files.entrySet())
      {
        byte[] content = Files.readAllBytes(new File(mRoot, item.getKey()).toPath());
        java.util.zip.CRC32 crc = new java.util.zip.CRC32();
        crc.update(content);
        assertEquals(item.getKey(), item.getValue().crc, crc.getValue());
      }
    }
    assertTrue("killed " + killed, killed > 2);
    install(apks[0], "k0", "b1");
    assertEquals(Trees.map(trees[0]), Trees.read(mRoot));
  }

  /** The process to kill. */
  public static void main(String[] args) throws Exception
  {
    AssetInstaller installer =
        new AssetInstaller(new File(args[0]), new File(args[1]), args[2], "b1", 3);
    System.out.write('r');
    System.out.flush();
    installer.install();
  }

  @Test
  public void threadsLeaveACoreFree()
  {
    assertEquals(1, AssetInstaller.defaultThreads(1));
    assertEquals(3, AssetInstaller.defaultThreads(4));
    assertEquals(4, AssetInstaller.defaultThreads(8));
  }
}
