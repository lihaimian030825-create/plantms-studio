import io.github.mzmine.datamodel.MZmineProject;
import io.github.mzmine.datamodel.RawDataFile;
import io.github.mzmine.datamodel.Scan;
import io.github.mzmine.datamodel.features.Feature;
import io.github.mzmine.datamodel.features.FeatureList;
import io.github.mzmine.datamodel.features.FeatureListRow;
import io.github.mzmine.modules.batchmode.BatchModeModule;
import io.github.mzmine.modules.batchmode.BatchQueue;
import io.github.mzmine.modules.tools.batchwizard.WizardSequence;
import io.github.mzmine.modules.tools.batchwizard.subparameters.WorkflowDdaWizardParameters;
import io.github.mzmine.modules.tools.batchwizard.subparameters.WizardStepParameters;
import io.github.mzmine.modules.tools.batchwizard.subparameters.factories.AnnotationWizardParameterFactory;
import io.github.mzmine.modules.tools.batchwizard.subparameters.factories.DataImportWizardParameterFactory;
import io.github.mzmine.modules.tools.batchwizard.subparameters.factories.FilterWizardParameterFactory;
import io.github.mzmine.modules.tools.batchwizard.subparameters.factories.IonInterfaceWizardParameterFactory;
import io.github.mzmine.modules.tools.batchwizard.subparameters.factories.IonMobilityWizardParameterFactory;
import io.github.mzmine.modules.tools.batchwizard.subparameters.factories.MassSpectrometerWizardParameterFactory;
import io.github.mzmine.modules.tools.batchwizard.subparameters.factories.workflows.WorkflowDDA;
import io.github.mzmine.project.impl.MZmineProjectImpl;
import java.io.BufferedWriter;
import java.io.File;
import java.lang.reflect.Method;
import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.Instant;
import java.util.List;

public class RunMZmineFeatureExport {
  public static void main(String[] args) throws Exception {
    if (args.length != 2) {
      throw new IllegalArgumentException("Usage: RunMZmineFeatureExport <input.mzML> <out.csv>");
    }
    File input = new File(args[0]);
    File out = new File(args[1]);
    out.getParentFile().mkdirs();

    BatchQueue queue = buildQueue();
    MZmineProject project = new MZmineProjectImpl();
    var task = BatchModeModule.runBatchQueue(
        queue, project, new File[] {input}, null, new File[0], null, Instant.now(), null, null);
    List<FeatureList> featureLists = getFeatureLists(project, task);

    try (BufferedWriter writer = Files.newBufferedWriter(out.toPath(), StandardCharsets.UTF_8)) {
      writer.write("feature_list,row_id,raw_file,average_mz,average_rt,max_height,max_area,number_features,has_ms2,feature_mz,feature_rt,feature_height,feature_area,feature_fwhm,feature_datapoints,rt_start,rt_end,mz_min,mz_max,ms2_scan_count,ms2_scan_numbers");
      writer.newLine();
      for (FeatureList flist : featureLists) {
        for (FeatureListRow row : flist.getRows()) {
          List<RawDataFile> rawFiles = row.getRawDataFiles();
          if (rawFiles.isEmpty()) {
            writeRow(writer, flist, row, null, null);
          } else {
            for (RawDataFile raw : rawFiles) {
              writeRow(writer, flist, row, raw, row.getFeature(raw));
            }
          }
        }
      }
    }
    System.out.println("project_feature_lists=" + project.getNumberOfFeatureLists());
    System.out.println("exported_feature_lists=" + featureLists.size());
    for (FeatureList flist : featureLists) {
      System.out.println("feature_list=" + flist.getName() + " rows=" + flist.getNumberOfRows());
    }
    System.out.println("csv=" + out.getAbsolutePath());
    System.exit(0);
  }

  @SuppressWarnings("unchecked")
  private static List<FeatureList> getFeatureLists(MZmineProject project, Object task) throws Exception {
    if (!project.getCurrentFeatureLists().isEmpty()) {
      return project.getCurrentFeatureLists();
    }
    for (String fieldName : new String[] {"createdFeatureLists", "previousCreatedFeatureLists"}) {
      Field field = task.getClass().getDeclaredField(fieldName);
      field.setAccessible(true);
      Object value = field.get(task);
      if (value instanceof List<?> list && !list.isEmpty() && list.get(0) instanceof FeatureList) {
        return (List<FeatureList>) value;
      }
    }
    return List.of();
  }

  private static BatchQueue buildQueue() throws Exception {
    var sequence = new WizardSequence();
    sequence.add(DataImportWizardParameterFactory.Data.create());
    sequence.add(IonInterfaceWizardParameterFactory.HPLC.create());
    sequence.add(IonMobilityWizardParameterFactory.NO_IMS.create());
    sequence.add(MassSpectrometerWizardParameterFactory.QTOF.create());
    sequence.add(FilterWizardParameterFactory.Filters.create());
    sequence.add(AnnotationWizardParameterFactory.Annotation.create());

    WizardStepParameters workflow = new WorkflowDDA().create();
    Method getParamSet = WizardStepParameters.class.getDeclaredMethod("getParamSet");
    getParamSet.setAccessible(true);
    var workflowParams = (io.github.mzmine.parameters.ParameterSet) getParamSet.invoke(workflow);
    workflowParams.setParameter(WorkflowDdaWizardParameters.applySpectralNetworking, false);
    workflowParams.setParameter(WorkflowDdaWizardParameters.analogSearch, false);
    workflowParams.setParameter(WorkflowDdaWizardParameters.exportSirius, false);
    workflowParams.setParameter(WorkflowDdaWizardParameters.exportGnps, false);
    workflowParams.setParameter(WorkflowDdaWizardParameters.exportAnnotationGraphics, false);
    sequence.add(workflow);
    sequence.sort();

    var queue = new WorkflowDDA().getBatchBuilder(sequence).createQueue();
    queue.removeIf(step -> {
      String className = step.getModule().getClass().getName();
      return !className.equals("io.github.mzmine.modules.io.import_rawdata_all.AllSpectralDataImportModule")
          && !className.equals("io.github.mzmine.modules.dataprocessing.featdet_massdetection.MassDetectionModule")
          && !className.equals("io.github.mzmine.modules.dataprocessing.featdet_adapchromatogrambuilder.ModularADAPChromatogramBuilderModule");
    });
    return queue;
  }

  private static void writeRow(BufferedWriter writer, FeatureList flist, FeatureListRow row,
      RawDataFile raw, Feature feature) throws Exception {
    String rawName = raw == null ? "" : raw.getName();
    String rtStart = "";
    String rtEnd = "";
    String mzMin = "";
    String mzMax = "";
    String featureMz = "";
    String featureRt = "";
    String featureHeight = "";
    String featureArea = "";
    String featureFwhm = "";
    String featurePoints = "";
    String ms2Count = "0";
    String ms2Scans = "";
    if (feature != null) {
      featureMz = str(feature.getMZ());
      featureRt = str(feature.getRT());
      featureHeight = str(feature.getHeight());
      featureArea = str(feature.getArea());
      featureFwhm = str(feature.getFWHM());
      featurePoints = Integer.toString(feature.getNumberOfDataPoints());
      var rtRange = feature.getRawDataPointsRTRange();
      var mzRange = feature.getRawDataPointsMZRange();
      if (rtRange != null) {
        rtStart = str(rtRange.lowerEndpoint());
        rtEnd = str(rtRange.upperEndpoint());
      }
      if (mzRange != null) {
        mzMin = str(mzRange.lowerEndpoint());
        mzMax = str(mzRange.upperEndpoint());
      }
      List<Scan> scans = feature.getAllMS2FragmentScans();
      if (scans != null && !scans.isEmpty()) {
        ms2Count = Integer.toString(scans.size());
        StringBuilder sb = new StringBuilder();
        for (Scan scan : scans) {
          if (!sb.isEmpty()) {
            sb.append(';');
          }
          sb.append(scan.getScanNumber());
        }
        ms2Scans = sb.toString();
      }
    }
    writer.write(String.join(",",
        csv(flist.getName()),
        csv(row.getID()),
        csv(rawName),
        csv(row.getAverageMZ()),
        csv(row.getAverageRT()),
        csv(row.getMaxHeight()),
        csv(row.getMaxArea()),
        csv(row.getNumberOfFeatures()),
        csv(row.hasMs2Fragmentation()),
        csv(featureMz),
        csv(featureRt),
        csv(featureHeight),
        csv(featureArea),
        csv(featureFwhm),
        csv(featurePoints),
        csv(rtStart),
        csv(rtEnd),
        csv(mzMin),
        csv(mzMax),
        csv(ms2Count),
        csv(ms2Scans)));
    writer.newLine();
  }

  private static String str(Object value) {
    return value == null ? "" : value.toString();
  }

  private static String csv(Object value) {
    String text = str(value);
    if (text.contains(",") || text.contains("\"") || text.contains("\n") || text.contains("\r")) {
      return "\"" + text.replace("\"", "\"\"") + "\"";
    }
    return text;
  }
}
